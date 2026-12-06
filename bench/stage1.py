#!/usr/bin/env python3
"""One-command Stage 1 evaluator for the GSIM-style SV backend.

Usage:
  python3 bench/stage1.py --ir <ir> --out <dir> [--rounds N] [--cap C]
      [--workspace <dir>] [--label <name>] [--reuse-model]

The input IR must be a valid v1 IR that is already pruned.  This tool never
prunes, drops side effects or shortens the image.  It builds the model under
``flock /home/abc/gsim-probe/build.lock``, compiles it, runs the full NPC
microbench image, checks UART/checksum/halt/cycles against the Stage 0 golden
values and writes ``results.json`` plus ``report.md`` in ``--out``.

``--rounds 1`` runs the prototype once.  ``--rounds N`` (N >= 2) runs the
existing interleaved Verilator/GSIM/prototype A/B harness on ``taskset -c 2``.
A separate ``--profile`` build records the A/G counters.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "gsim-sv-stage1-v1"
SCHEMA_VERSION = 1

GOLDEN = {
    "uart_sha256": "0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e",
    "uart_bytes": 513,
    "uart_checksum": "201d82f4a3363350",
    "halt_pc": 0x80003AA6,
    "halt_code": 0,
    "cycles": 1510403,
    "trap": "good",
    "exit_code": 0,
}

DEFAULT_IMAGE = Path(
    "/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/"
    "microbench-riscv64gc-npc.bin"
)
DEFAULT_VERILATOR = Path(
    "/home/abc/ysyx-workbench/npc/build/"
    "2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/"
    "0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991/"
    "ysyx_26030103_npc"
)
DEFAULT_GSIM = Path(
    "/home/abc/npc-gsim-bench/npc/build/"
    "0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/"
    "623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/gsim"
)
DEFAULT_LOCK = Path("/home/abc/gsim-probe/build.lock")

FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MIN_AVAILABLE_GIB = 6.0
DEFAULT_RUN_TIMEOUT_S = 300.0
AB_OUTER_TIMEOUT_S = 900.0
PROFILE_RE = re.compile(
    r"GSIM_PROFILE\s+groups_checked=(\d+)\s+groups_active=(\d+)"
    r"\s+ops_evaluated=(\d+)"
)

CHECK_FIELDS = (
    ("trap", GOLDEN["trap"]),
    ("exit_code", GOLDEN["exit_code"]),
    ("halt_pc", GOLDEN["halt_pc"]),
    ("halt_code", GOLDEN["halt_code"]),
    ("cycles", GOLDEN["cycles"]),
    ("uart_bytes", GOLDEN["uart_bytes"]),
    ("uart_sha256", GOLDEN["uart_sha256"]),
    ("uart_checksum", GOLDEN["uart_checksum"]),
)


class StepError(RuntimeError):
    def __init__(self, message, record=None):
        super().__init__(message)
        self.record = record or {}


class LowMemoryError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fnv1a64(data: bytes) -> str:
    value = FNV_OFFSET
    for byte in data:
        value = ((value ^ byte) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return f"{value:016x}"


def load_json(path: Path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def available_gib() -> float:
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return float("inf")
    match = re.search(r"^MemAvailable:\s+(\d+)\s+kB", text, re.MULTILINE)
    if match is None:
        return float("inf")
    return int(match.group(1)) / 1024 / 1024


def require_memory(min_gib: float = MIN_AVAILABLE_GIB) -> float:
    avail = available_gib()
    if avail < min_gib:
        raise LowMemoryError(
            f"available memory {avail:.1f} GiB < {min_gib:.0f} GiB; refusing to build"
        )
    return avail


def flock_command(lock: Path, command: list[str]) -> list[str]:
    return ["flock", str(lock), *command]


def _descendants(pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
            fields = stat.rsplit(")", 1)[1].split()
            ppid = int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry.name))
    found: list[int] = []
    stack = [pid]
    while stack:
        parent = stack.pop()
        for child in children.get(parent, []):
            found.append(child)
            stack.append(child)
    return found


def _kill_tree(pid: int) -> None:
    pids = _descendants(pid)
    own_group = os.getpgrp()
    groups = {pid}
    for child in pids:
        try:
            groups.add(os.getpgid(child))
        except ProcessLookupError:
            pass
    groups.discard(own_group)
    for group in groups:
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for target in [pid] + pids:
        try:
            os.kill(target, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_step(
    command: list[str],
    cwd: Path,
    log_path: Path,
    timeout: float | None = None,
) -> dict:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    record = {
        "command": command,
        "cwd": str(cwd),
        "log": str(log_path),
    }
    try:
        with open(log_path, "wb") as log:
            process = subprocess.Popen(
                command,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                record["exit_code"] = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(process.pid)
                process.wait()
                record["exit_code"] = None
                record["timed_out"] = True
                record["wall_s"] = time.monotonic() - started
                raise StepError(
                    f"timeout after {timeout}s: {shlex.join(command)}", record
                )
    except OSError as error:
        record["exit_code"] = None
        record["wall_s"] = time.monotonic() - started
        raise StepError(f"{error}: {shlex.join(command)}", record)
    record["wall_s"] = time.monotonic() - started
    if record["exit_code"] != 0:
        raise StepError(
            f"command failed ({record['exit_code']}): {shlex.join(command)}; "
            f"log {log_path}",
            record,
        )
    return record


def rss_exec(argv: list[str]) -> int:
    """Hidden mode: run a command, append its peak RSS (KiB) to a log."""
    if len(argv) < 3 or argv[1] != "--":
        sys.stderr.write("usage: stage1.py --rss-exec <log> -- <command...>\n")
        return 2
    log_path = Path(argv[0])
    command = argv[2:]
    pid = os.fork()
    if pid == 0:
        try:
            os.execvp(command[0], command)
        except OSError as error:
            sys.stderr.write(f"rss-exec: {error}\n")
            os._exit(127)
    _, status, usage = os.wait4(pid, 0)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(f"{usage.ru_maxrss}\n")
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return 1


def read_rss_log(path: Path) -> list[int]:
    if not path.is_file():
        return []
    values = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            values.append(int(line))
    return values


def prepare_rss_log(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


def _codegen(
    workspace: Path,
    ir_path: Path,
    model_dir: Path,
    cap: int,
    profile: bool,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    require_memory()
    command = [
        sys.executable,
        "-m",
        "gen.codegen",
        "--ir",
        str(ir_path),
        "--out",
        str(model_dir),
        "--max-supernode",
        str(cap),
    ]
    if profile:
        command.append("--profile")
    return run_step(flock_command(lock, command), workspace, log_path, timeout)


def _compile(
    workspace: Path,
    model_dir: Path,
    binary: Path,
    profile: bool,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    require_memory()
    compiler = os.environ.get("CXX", "g++")
    command = [compiler, "-O3", "-std=c++17"]
    if profile:
        command.append("-DGSIM_PROFILE")
    command += [
        "-I",
        str(model_dir),
        str(model_dir / "model.cpp"),
        str(workspace / "bench" / "npc_main.cpp"),
        "-o",
        str(binary),
    ]
    return run_step(flock_command(lock, command), workspace, log_path, timeout)


def _run_one(
    workspace: Path,
    script: Path,
    name: str,
    image: Path,
    binary: Path,
    model_dir: Path,
    out_dir: Path,
    json_path: Path,
    rss_log: Path,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    command = [
        sys.executable,
        str(workspace / "bench" / "run_one.py"),
        "--name",
        name,
        "--image",
        str(image),
        "--out-dir",
        str(out_dir),
        "--json",
        str(json_path),
        "--sim-exe",
        str(binary),
        "--model-dir",
        str(model_dir),
    ]
    if timeout is not None:
        command += ["--timeout", str(timeout)]
    command += [
        "--",
        sys.executable,
        str(script),
        "--rss-exec",
        str(rss_log),
        "--",
        str(binary),
    ]
    outer = timeout + 300 if timeout is not None else None
    return run_step(flock_command(lock, command), workspace, log_path, outer)


def _run_ab(
    workspace: Path,
    script: Path,
    image: Path,
    verilator: Path,
    gsim: Path,
    binary: Path,
    model_dir: Path,
    rounds: int,
    cpus: str,
    out_dir: Path,
    rss_log: Path,
    lock: Path,
    log_path: Path,
    timeout: float | None,
) -> dict:
    prototype = shlex.join(
        [
            sys.executable,
            str(script),
            "--rss-exec",
            str(rss_log),
            "--",
            str(binary),
        ]
    )
    command = [
        sys.executable,
        str(workspace / "bench" / "run_ab.py"),
        "--image",
        str(image),
        "--baseline",
        f"{shlex.quote(str(verilator))} {{image}}",
        "--gsim",
        f"{shlex.quote(str(gsim))} {{image}}",
        "--prototype",
        f"{prototype} {{image}}",
        "--runs",
        str(rounds),
        "--cpus",
        str(cpus),
        "--out-dir",
        str(out_dir),
        "--sim-exe",
        f"verilator={verilator}",
        "--sim-exe",
        f"gsim={gsim}",
        "--sim-exe",
        f"prototype={binary}",
        "--model-dir",
        f"prototype={model_dir}",
    ]
    if timeout is not None:
        command += ["--timeout", str(timeout)]
    return run_step(
        flock_command(lock, command), workspace, log_path, AB_OUTER_TIMEOUT_S
    )


def ir_metrics(workspace: Path, ir_path: Path, cap: int) -> dict:
    sys.path.insert(0, str(workspace))
    try:
        from gen import group as group_mod  # noqa: WPS433
        from gen import ir as ir_mod  # noqa: WPS433
        from gen.opt import census as census_mod  # noqa: WPS433
        from gen.opt import util  # noqa: WPS433
    finally:
        sys.path.pop(0)

    design = util.load(str(ir_path))
    census = census_mod.census(design, want_groups=False, want_patterns=False)
    partition = group_mod.partition(ir_mod.IR(design), cap=cap)
    cut = 0
    for op in design["ops"]:
        group_id = partition.group_of.get(op["id"])
        if group_id is None:
            continue
        for arg in op.get("args", ()):
            if arg in partition.group_of and partition.group_of[arg] != group_id:
                cut += 1
    return {
        "F": census["ops"],
        "M": census["materialized_nodes"],
        "C": cut,
        "groups": len(partition.groups),
        "group_avg_ops": round(
            sum(len(members) for members in partition.groups)
            / max(1, len(partition.groups)),
            2,
        ),
        "group_max_ops": max(
            (len(members) for members in partition.groups), default=0
        ),
        "dp_reported_cut_edges": partition.stats.get("cut_edges"),
        "materialized_parts": census["materialized_parts"],
    }


def uart_checksum(record: dict) -> str | None:
    path = record.get("uart_path")
    if path and Path(path).is_file():
        return fnv1a64(Path(path).read_bytes())
    return record.get("uart_checksum")


def check_record(prefix: str, record: dict) -> list[dict]:
    observed = dict(record)
    observed["uart_checksum"] = uart_checksum(record)
    checks = []
    for field, expected in CHECK_FIELDS:
        value = observed.get(field)
        checks.append(
            {
                "check": f"{prefix}.{field}",
                "expected": expected,
                "observed": value,
                "ok": value == expected,
            }
        )
    return checks


def parse_profile(stderr_path: Path) -> dict | None:
    if not stderr_path.is_file():
        return None
    text = stderr_path.read_text(encoding="utf-8", errors="replace")
    match = PROFILE_RE.search(text)
    if match is None:
        return None
    return {
        "groups_checked": int(match.group(1)),
        "groups_active": int(match.group(2)),
        "ops_evaluated": int(match.group(3)),
    }


def reference_verilator_wall(workspace: Path) -> tuple[float | None, str | None]:
    path = workspace / "bench" / "results" / "ab-proto" / "results.json"
    if not path.is_file():
        return None, None
    try:
        payload = load_json(path)
        wall = payload["candidates"]["baseline"]["summary"]["wall_s"]["median"]
    except (KeyError, TypeError, ValueError):
        return None, None
    if wall is None:
        return None, None
    return float(wall), str(path)


def _summary(runs: list[dict], key: str) -> dict:
    values = [run[key] for run in runs if run.get(key) is not None]
    if not values:
        return {"median": None, "min": None, "max": None}
    return {
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
    }


def _run_view(record: dict, rss_kb: int | None = None) -> dict:
    keys = (
        "index",
        "wall_s",
        "user_s",
        "sys_s",
        "cycles",
        "halt_pc",
        "halt_pc_hex",
        "halt_code",
        "trap",
        "exit_code",
        "timed_out",
        "uart_sha256",
        "uart_bytes",
        "uart_stream",
        "stdout_path",
        "stderr_path",
        "uart_path",
    )
    view = {key: record.get(key) for key in keys}
    view["uart_checksum"] = uart_checksum(record)
    view["rss_kb"] = rss_kb
    return view


def format_table(rows: list[list[str]], header: list[str]) -> str:
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def write_report(doc: dict, path: Path) -> None:
    metrics = doc.get("metrics") or {}
    ir = doc.get("ir") or {}
    build = doc.get("build") or {}
    runs = doc.get("runs") or []
    wall = runs[0].get("wall_s") if runs else None
    speed = doc.get("speedup_vs_verilator")
    rows = [
        [
            "prototype",
            f"{wall:.3f}" if wall is not None else "-",
            f"{speed:.2f}x" if speed is not None else "-",
            str(runs[0].get("cycles")) if runs else "-",
            (runs[0].get("uart_sha256") or "-")[:16] if runs else "-",
            f"{metrics.get('A'):.0f}" if metrics.get("A") is not None else "-",
            str(ir.get("C", "-")),
            str(ir.get("M", "-")),
            str(build.get("text_bytes", "-")),
            doc.get("status", "-"),
        ]
    ]
    lines = [
        f"# Stage 1 result: {doc.get('label')}",
        "",
        f"- status: **{doc.get('status')}**",
        f"- created: {doc.get('created')}",
        f"- ir: `{ir.get('path')}` (F={ir.get('F')}, M={ir.get('M')}, "
        f"C={ir.get('C')}, groups={ir.get('groups')}, cap={ir.get('cap')})",
        f"- wall: {wall if wall is not None else '-'} s"
        + (
            f"  ({doc.get('verilator_wall_s'):.3f} s Verilator -> "
            f"{speed:.2f}x)"
            if speed is not None and doc.get("verilator_wall_s")
            else ""
        ),
        f"- cycles: {runs[0].get('cycles') if runs else '-'}",
        f"- uart: {runs[0].get('uart_bytes') if runs else '-'} B, "
        f"sha256 {runs[0].get('uart_sha256') if runs else '-'}",
        f"- uart checksum: {runs[0].get('uart_checksum') if runs else '-'}",
        f"- halt: pc {runs[0].get('halt_pc_hex') if runs else '-'}, "
        f"code {runs[0].get('halt_code') if runs else '-'}",
        f"- model source: {doc.get('model', {}).get('source_bytes')} B; "
        f".text: {build.get('text_bytes')} B; "
        f"max RSS: {doc.get('rss_kb')} KiB",
        f"- A: {metrics.get('A')} ops/cycle; "
        f"G: {metrics.get('G_checked_per_cycle')} checked / "
        f"{metrics.get('G_active_per_cycle')} active per cycle",
        "",
        format_table(
            rows,
            [
                "sim",
                "wall s",
                "speedup",
                "cycles",
                "uart sha",
                "A",
                "C",
                "M",
                "text B",
                "status",
            ],
        ),
    ]
    mismatches = doc.get("mismatches") or []
    if mismatches:
        lines.append("## Mismatches")
        lines.append("")
        for item in mismatches:
            lines.append(
                f"- `{item['check']}` expected `{item['expected']}` "
                f"observed `{item['observed']}`"
            )
        lines.append("")
    if doc.get("error"):
        lines.append("## Error")
        lines.append("")
        lines.append(doc["error"])
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _check_ir_input(ir_path: Path) -> dict:
    design = load_json(ir_path)
    if design.get("format") != "gsim-sv-ir":
        raise SystemExit(f"{ir_path}: not a gsim-sv-ir file")
    if design.get("version") != 1:
        raise SystemExit(f"{ir_path}: unsupported IR version {design.get('version')}")
    return design


def _model_source_bytes(model_dir: Path) -> int:
    return sum(path.stat().st_size for path in sorted(model_dir.glob("*.cpp")))


def _text_bytes(binary: Path) -> int | None:
    try:
        proc = subprocess.run(
            ["readelf", "-S", "-W", str(binary)],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in proc.stdout.splitlines():
        if re.search(r"\]\s+\.text\s+", line):
            fields = line.split()
            for index, field in enumerate(fields):
                if field == ".text":
                    try:
                        return int(fields[index + 4], 16)
                    except (IndexError, ValueError):
                        return None
    return None


def _up_to_date(binary: Path, inputs: list[Path]) -> bool:
    if not binary.is_file():
        return False
    stamp = binary.stat().st_mtime
    return all(path.is_file() and path.stat().st_mtime <= stamp for path in inputs)


def _stamp_path(model_dir: Path) -> Path:
    return model_dir / ".stage1_build.json"


def _write_stamp(model_dir: Path, ir_sha256: str, cap: int, profile: bool) -> None:
    _stamp_path(model_dir).write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "ir_sha256": ir_sha256,
                "cap": cap,
                "profile": profile,
            },
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def _stamp_matches(
    model_dir: Path, ir_sha256: str, cap: int, profile: bool
) -> bool:
    if not (model_dir / "model.cpp").is_file():
        return False
    if not (model_dir / "model.h").is_file():
        return False
    path = _stamp_path(model_dir)
    if not path.is_file():
        return False
    try:
        stamp = load_json(path)
    except (OSError, ValueError):
        return False
    return (
        stamp.get("schema") == SCHEMA
        and stamp.get("ir_sha256") == ir_sha256
        and stamp.get("cap") == cap
        and stamp.get("profile") is profile
    )


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "--rss-exec":
        return rss_exec(argv[1:])

    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--cap", type=int, default=35)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--label", default=None)
    parser.add_argument("--reuse-model", action="store_true")
    parser.add_argument("--image", type=Path, default=DEFAULT_IMAGE)
    parser.add_argument("--verilator-bin", type=Path, default=DEFAULT_VERILATOR)
    parser.add_argument("--gsim-bin", type=Path, default=DEFAULT_GSIM)
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--timeout", type=float, default=DEFAULT_RUN_TIMEOUT_S)
    args = parser.parse_args(argv)

    if args.rounds < 1:
        parser.error("--rounds must be >= 1")
    if args.cap < 1:
        parser.error("--cap must be >= 1")

    workspace = (
        args.workspace.resolve()
        if args.workspace is not None
        else Path(__file__).resolve().parent.parent
    )
    if not (workspace / "gen" / "codegen.py").is_file():
        parser.error(f"--workspace {workspace} has no gen/codegen.py")
    if not (workspace / "bench" / "npc_main.cpp").is_file():
        parser.error(f"--workspace {workspace} has no bench/npc_main.cpp")

    ir_path = args.ir.resolve()
    if not ir_path.is_file():
        parser.error(f"--ir {ir_path} does not exist")
    image = args.image.resolve()
    if not image.is_file():
        parser.error(f"--image {image} does not exist")
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).resolve()

    _check_ir_input(ir_path)

    label = args.label or out_dir.name
    model_dir = out_dir / "model"
    profile_model_dir = out_dir / "profile" / "model"
    binary = out_dir / "npc_proto"
    profile_binary = out_dir / "profile" / "npc_profile"
    lock = args.lock

    doc: dict = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created": utc_now(),
        "label": label,
        "workspace": str(workspace),
        "out_dir": str(out_dir),
        "image": {
            "path": str(image),
            "sha256": sha256_file(image),
            "bytes": image.stat().st_size,
        },
        "ir": {
            "path": str(ir_path),
            "sha256": sha256_file(ir_path),
            "bytes": ir_path.stat().st_size,
            "cap": args.cap,
        },
        "options": {
            "rounds": args.rounds,
            "cap": args.cap,
            "reuse_model": args.reuse_model,
            "cpu": args.cpu,
            "lock": str(lock),
            "timeout_s": args.timeout,
        },
        "golden": GOLDEN,
        "status": "FAIL",
        "checks": [],
        "mismatches": [],
        "steps": {},
        "runs": [],
        "ab": None,
        "metrics": {},
        "model": {},
        "build": {},
        "profile_build": {},
    }

    def finish(status: str, error: str | None = None) -> int:
        doc["status"] = status
        if error:
            doc["error"] = error
        (out_dir / "results.json").write_text(
            json.dumps(doc, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        write_report(doc, out_dir / "report.md")
        print(f"status: {status}")
        print(f"json:   {out_dir / 'results.json'}")
        print(f"report: {out_dir / 'report.md'}")
        return 0 if status == "PASS" else 1

    try:
        doc["ir"].update(ir_metrics(workspace, ir_path, args.cap))

        ir_sha = doc["ir"]["sha256"]
        model_reused = args.reuse_model and _stamp_matches(
            model_dir, ir_sha, args.cap, False
        )
        if not model_reused:
            doc["steps"]["codegen"] = _codegen(
                workspace,
                ir_path,
                model_dir,
                args.cap,
                False,
                lock,
                out_dir / "logs" / "codegen.log",
                args.timeout,
            )
            _write_stamp(model_dir, ir_sha, args.cap, False)
        binary_reused = model_reused and _up_to_date(
            binary,
            [
                model_dir / "model.cpp",
                model_dir / "model.h",
                workspace / "bench" / "npc_main.cpp",
            ],
        )
        if not binary_reused:
            doc["steps"]["compile"] = _compile(
                workspace,
                model_dir,
                binary,
                False,
                lock,
                out_dir / "logs" / "compile.log",
                args.timeout,
            )
        doc["model"] = {
            "dir": str(model_dir),
            "source_files": len(list(model_dir.glob("*.cpp"))),
            "source_bytes": _model_source_bytes(model_dir),
        }
        doc["build"] = {
            "binary": str(binary),
            "binary_sha256": sha256_file(binary),
            "text_bytes": _text_bytes(binary),
            "compiler": os.environ.get("CXX", "g++"),
            "flags": "-O3 -std=c++17",
            "compile_wall_s": (doc["steps"].get("compile") or {}).get("wall_s"),
        }

        rss_log = out_dir / "logs" / "rss.log"
        prepare_rss_log(rss_log)
        if args.rounds == 1:
            run_json = out_dir / "run" / "run.json"
            doc["steps"]["run"] = _run_one(
                workspace,
                script,
                "prototype",
                image,
                binary,
                model_dir,
                out_dir / "run",
                run_json,
                rss_log,
                lock,
                out_dir / "logs" / "run.log",
                args.timeout,
            )
            payload = load_json(run_json)
            rss = read_rss_log(rss_log)
            doc["runs"] = [
                _run_view(record, rss[index] if index < len(rss) else None)
                for index, record in enumerate(payload["runs"])
            ]
            doc["speedup_vs_verilator"] = None
        else:
            if not args.verilator_bin.is_file():
                raise StepError(f"missing Verilator binary: {args.verilator_bin}")
            if not args.gsim_bin.is_file():
                raise StepError(f"missing GSIM binary: {args.gsim_bin}")
            ab_dir = out_dir / "ab"
            doc["steps"]["ab"] = _run_ab(
                workspace,
                script,
                image,
                args.verilator_bin,
                args.gsim_bin,
                binary,
                model_dir,
                args.rounds,
                args.cpu,
                ab_dir,
                rss_log,
                lock,
                out_dir / "logs" / "ab.log",
                args.timeout,
            )
            payload = load_json(ab_dir / "results.json")
            candidates = payload["candidates"]
            rss = read_rss_log(rss_log)
            proto_runs = candidates["prototype"]["runs"]
            doc["runs"] = [
                _run_view(record, rss[index] if index < len(rss) else None)
                for index, record in enumerate(proto_runs)
            ]
            ab = {
                "dir": str(ab_dir),
                "results_json": str(ab_dir / "results.json"),
                "report_md": str(ab_dir / "report.md"),
                "checks_passed": payload.get("checks", {}).get("passed"),
                "candidates": {},
            }
            for name, candidate in candidates.items():
                summary = candidate.get("summary", {})
                ab["candidates"][name] = {
                    "wall_s": summary.get("wall_s"),
                    "user_s": summary.get("user_s"),
                    "sys_s": summary.get("sys_s"),
                    "cycles": summary.get("cycles"),
                    "runs": [
                        _run_view(record) for record in candidate.get("runs", [])
                    ],
                }
            doc["ab"] = ab
            baseline_wall = ab["candidates"]["baseline"]["wall_s"]["median"]
            gsim_wall = ab["candidates"]["gsim"]["wall_s"]["median"]
            proto_wall = ab["candidates"]["prototype"]["wall_s"]["median"]
            doc["verilator_wall_s"] = baseline_wall
            doc["verilator_wall_source"] = "live interleaved A/B"
            doc["gsim_wall_s"] = gsim_wall
            if proto_wall:
                doc["speedup_vs_verilator"] = (
                    baseline_wall / proto_wall if baseline_wall else None
                )
                doc["speedup_vs_gsim"] = gsim_wall / proto_wall if gsim_wall else None

        if args.rounds == 1:
            wall = doc["runs"][0]["wall_s"] if doc["runs"] else None
            ref_wall, ref_source = reference_verilator_wall(workspace)
            doc["verilator_wall_s"] = ref_wall
            doc["verilator_wall_source"] = ref_source
            if wall and ref_wall:
                doc["speedup_vs_verilator"] = ref_wall / wall

        doc["rss_kb"] = max(
            (run.get("rss_kb") or 0 for run in doc["runs"]), default=None
        )
        if doc["rss_kb"] in (0, None):
            doc["rss_kb"] = None

        checks: list[dict] = []
        for index, run in enumerate(doc["runs"]):
            checks.extend(check_record(f"run{index + 1}", run))
        if doc.get("ab"):
            if doc["ab"].get("checks_passed") is not True:
                checks.append(
                    {
                        "check": "ab.checks_passed",
                        "expected": True,
                        "observed": doc["ab"].get("checks_passed"),
                        "ok": False,
                    }
                )
            for name in ("baseline", "gsim"):
                candidate = doc["ab"]["candidates"].get(name) or {}
                for index, run in enumerate(candidate.get("runs") or []):
                    checks.extend(check_record(f"ab.{name}.run{index + 1}", run))

        profile_model_reused = args.reuse_model and _stamp_matches(
            profile_model_dir, ir_sha, args.cap, True
        )
        if not profile_model_reused:
            doc["steps"]["profile_codegen"] = _codegen(
                workspace,
                ir_path,
                profile_model_dir,
                args.cap,
                True,
                lock,
                out_dir / "logs" / "profile_codegen.log",
                args.timeout,
            )
            _write_stamp(profile_model_dir, ir_sha, args.cap, True)
        profile_binary_reused = profile_model_reused and _up_to_date(
            profile_binary,
            [
                profile_model_dir / "model.cpp",
                profile_model_dir / "model.h",
                workspace / "bench" / "npc_main.cpp",
            ],
        )
        if not profile_binary_reused:
            doc["steps"]["profile_compile"] = _compile(
                workspace,
                profile_model_dir,
                profile_binary,
                True,
                lock,
                out_dir / "logs" / "profile_compile.log",
                args.timeout,
            )
        doc["profile_build"] = {
            "model_dir": str(profile_model_dir),
            "binary": str(profile_binary),
            "source_bytes": _model_source_bytes(profile_model_dir),
            "text_bytes": _text_bytes(profile_binary),
            "compile_wall_s": (doc["steps"].get("profile_compile") or {}).get(
                "wall_s"
            ),
        }

        profile_rss = out_dir / "logs" / "profile_rss.log"
        prepare_rss_log(profile_rss)
        profile_run_json = out_dir / "profile" / "run" / "run.json"
        doc["steps"]["profile_run"] = _run_one(
            workspace,
            script,
            "prototype_profile",
            image,
            profile_binary,
            profile_model_dir,
            out_dir / "profile" / "run",
            profile_run_json,
            profile_rss,
            lock,
            out_dir / "logs" / "profile_run.log",
            args.timeout,
        )
        profile_payload = load_json(profile_run_json)
        profile_record = profile_payload["runs"][0]
        profile_rss_values = read_rss_log(profile_rss)
        doc["profile_run"] = _run_view(
            profile_record,
            profile_rss_values[0] if profile_rss_values else None,
        )
        checks.extend(check_record("profile", doc["profile_run"]))
        counters = parse_profile(Path(profile_record["stderr_path"]))
        if counters is None:
            checks.append(
                {
                    "check": "profile.counters",
                    "expected": "GSIM_PROFILE line",
                    "observed": None,
                    "ok": False,
                }
            )
            doc["metrics"] = {}
        else:
            cycles = profile_record.get("cycles") or GOLDEN["cycles"]
            doc["metrics"] = {
                **counters,
                "cycles": cycles,
                "A": counters["ops_evaluated"] / cycles,
                "G_checked_per_cycle": counters["groups_checked"] / cycles,
                "G_active_per_cycle": counters["groups_active"] / cycles,
            }

        doc["checks"] = checks
        doc["mismatches"] = [item for item in checks if not item["ok"]]
        return finish("PASS" if not doc["mismatches"] else "FAIL")
    except LowMemoryError as error:
        return finish("FAIL", str(error))
    except StepError as error:
        if error.record:
            doc["steps"].setdefault("failed", error.record)
        return finish("FAIL", str(error))
    except (OSError, ValueError, KeyError) as error:
        return finish("FAIL", f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    sys.exit(main())
