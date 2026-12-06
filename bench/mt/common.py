#!/usr/bin/env python3
"""Shared helpers for the MT correctness and A/B harnesses."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

MT_DIR = Path(__file__).resolve().parent
BENCH_DIR = MT_DIR.parent
ROOT = BENCH_DIR.parent
sys.path.insert(0, str(BENCH_DIR))
import run_one  # noqa: E402
import stage1  # noqa: E402

SCHEMA = "gsim-sv-mt-ab-v2"
DEFAULT_IMAGE = stage1.DEFAULT_IMAGE
DEFAULT_VERILATOR_T1 = stage1.DEFAULT_VERILATOR
DEFAULT_GOLDEN = BENCH_DIR / "data" / "stage2_golden_uart.bin"
BENCH_LOCK = Path("/home/abc/gsim-probe/bench.lock")
BUILD_LOCK = Path("/home/abc/gsim-probe/build.lock")
PREFIX_CYCLES = 200000
PREFIX_BYTES = 80
PREFIX_SHA256 = "1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274"
GOLDEN = dict(stage1.GOLDEN)
CHECK_ORDER = (
    "trap",
    "exit_code",
    "halt_pc",
    "halt_code",
    "cycles",
    "uart_bytes",
    "uart_sha256",
    "uart_checksum",
)
CORES = {
    1: "3",
    2: "3,4",
    4: "3,4,5,8",
    8: "3,4,5,8,9,10,11,12",
}
DEFAULT_VERILATOR_ROOT = ROOT / "out" / "mt" / "verilator"
DEFAULT_PROTO_T1 = ROOT / "out" / "mt" / "npc_t1"
DEFAULT_PROTO_MODEL_T1 = ROOT / "out" / "mt" / "model_t1"
PUBLISHED_T1_WALL = 3.9015
PUBLISHED_T1 = {"clang++": 3.9015, "g++": 4.1788, "gcc-pgo": 2.9758}
GSIM_WALL = 2.870
VERILATOR_T4_WALL = 7.01
GATE_RATIO = 1.8
GATE_RATIOS = (1.8, 1.98)
P7_FLAGS = ("--lazy-pre", "--commit-changed")
PGO_MARKERS = ("-fprofile-use", "-fprofile-generate", "profile-use", "pgo")
VERILATOR_REF = {1: 12.76, 2: 9.68, 4: 7.01}
PUBLISHED_META = {
    "clang++": {"text_bytes": 1017687, "rss_kb": 136084},
    "g++": {"text_bytes": 1421000, "rss_kb": 136408},
    "gcc-pgo": {"text_bytes": 1451865, "rss_kb": 136520},
}


def has_p7_flags(text: str | None) -> bool:
    return bool(text) and all(flag in text for flag in P7_FLAGS)

HIT_RE = re.compile(r"HIT\s+(GOOD|BAD)\s+TRAP")
CYCLES_RE = re.compile(r"cycles\s*[= ]\s*([0-9][0-9,]*)")
PC_RE = re.compile(r"pc\s*=\s*0x([0-9a-fA-F]+)")
CODE_RE = re.compile(r"code\s*=\s*([0-9]+)")
TIMEOUT_RE = re.compile(r"GSIM_PROTO timeout cycles=([0-9]+)")
THREADS_RE = re.compile(r"--threads\s+([0-9]+)")
MEANINGFUL_LOAD = 5.0


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return stage1.sha256_file(path)


def fnv1a64(data: bytes) -> str:
    return stage1.fnv1a64(data)


def parse_mapping(items: list[str], kind: str) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for item in items:
        thread, sep, value = item.partition("=")
        if not sep or not value:
            raise SystemExit(f"{kind}: expected T=VALUE, got {item!r}")
        mapping[int(thread)] = value
    return mapping


def parse_cores(items: list[str]) -> dict[int, str]:
    cores = dict(CORES)
    cores.update(parse_mapping(items, "--cores"))
    return cores


def check_core_count(thread: int, cores: str) -> None:
    count = len([item for item in cores.split(",") if item.strip()])
    if thread >= 8 and count < 8:
        raise SystemExit(
            f"T={thread} requires at least 8 dedicated cores, got {cores!r}"
        )


def model_source_size(path: Path | None) -> dict | None:
    if path is None or not path.is_dir():
        return None
    detail = {"dir": str(path), "cpp_files": 0, "cpp_bytes": 0,
              "header_files": 0, "header_bytes": 0}
    for suffix, count_key, bytes_key in (
        ("*.cpp", "cpp_files", "cpp_bytes"),
        ("*.h", "header_files", "header_bytes"),
    ):
        files = sorted(path.glob(suffix))
        detail[count_key] = len(files)
        detail[bytes_key] = sum(item.stat().st_size for item in files)
    detail["bytes"] = detail["cpp_bytes"] + detail["header_bytes"]
    return detail


def parse_meta(stderr: bytes) -> dict:
    text = stderr.decode("utf-8", errors="replace")
    trap = HIT_RE.search(text)
    cycles = CYCLES_RE.search(text)
    pc = PC_RE.search(text)
    code = CODE_RE.search(text)
    timeout = TIMEOUT_RE.search(text)
    halt_pc = int(pc.group(1), 16) if pc else None
    halt_code = None
    if trap is not None and trap.group(1) == "GOOD":
        halt_code = 0
    elif code is not None:
        halt_code = int(code.group(1))
    return {
        "trap": trap.group(1).lower() if trap else None,
        "halt_pc": halt_pc,
        "halt_pc_hex": f"0x{halt_pc:016x}" if halt_pc is not None else None,
        "halt_code": halt_code,
        "cycles": int(cycles.group(1).replace(",", "")) if cycles else None,
        "timed_out_at": int(timeout.group(1)) if timeout else None,
    }


def run_fields(record: dict, uart: bytes) -> dict:
    fields = {
        "trap": record["trap"],
        "exit_code": record["exit_code"],
        "halt_pc": record["halt_pc"],
        "halt_code": record["halt_code"],
        "cycles": record["cycles"],
        "uart_bytes": len(uart),
        "uart_sha256": sha256_bytes(uart),
        "uart_checksum": fnv1a64(uart),
    }
    return fields


def compare_fields(observed: dict, expected: dict) -> dict | None:
    for field in CHECK_ORDER:
        if observed.get(field) != expected.get(field):
            return {
                "field": field,
                "expected": expected.get(field),
                "observed": observed.get(field),
            }
    return None


def core_busy(cores: list[int]) -> list[str]:
    try:
        text = subprocess.run(
            ["ps", "-eo", "psr=,pcpu=,comm="],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        return []
    busy: list[str] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        try:
            core = int(fields[0])
            load = float(fields[1])
        except ValueError:
            continue
        if core not in cores or load <= MEANINGFUL_LOAD or fields[2] == "ps":
            continue
        busy.append(f"core {core}: {fields[2]} {load:.0f}%")
    return busy


def other_simulators(exclude: set[int]) -> list[str]:
    busy: list[str] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in exclude:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if not argv:
            continue
        base = Path(argv[0]).name
        if (
            base == "npc"
            or base.startswith("npc_")
            or base.endswith("_npc")
            or base == "gsim"
            or "verilator" in base
        ):
            busy.append(f"{pid}: {' '.join(argv)[:120]}")
    return busy


def wait_quiet(cores: list[int], timeout: float) -> list[str]:
    deadline = time.monotonic() + timeout
    while True:
        busy = core_busy(cores)
        if not busy:
            return []
        if time.monotonic() >= deadline:
            return busy
        time.sleep(5)


def run_locked(
    lock: Path,
    cores: str,
    argv: list[str],
    stdout_path: Path,
    stderr_path: Path,
    timeout: float,
    env: dict[str, str] | None = None,
) -> dict:
    start_path = stdout_path.with_suffix(".start")
    inner = (
        f"date +%s.%N > {shlex.quote(str(start_path))}; exec "
        + shlex.join(["taskset", "-c", cores, *[str(item) for item in argv]])
    )
    command = ["flock", str(lock), "-c", inner]
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    started = time.monotonic()
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            env=child_env,
            start_new_session=True,
        )
        timed_out = False
        status = None
        usage = None
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            if time.monotonic() - started > timeout:
                timed_out = True
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.02)
    outer_wall = time.monotonic() - started
    process.returncode = os.waitstatus_to_exitcode(status)
    started_real = None
    try:
        started_real = float(start_path.read_text().strip())
    except (OSError, ValueError):
        pass
    wall = outer_wall
    if started_real is not None:
        wall = max(0.0, time.time() - started_real)
    return {
        "command": command,
        "wall_s": wall,
        "outer_wall_s": outer_wall,
        "lock_wait_s": max(0.0, outer_wall - wall),
        "user_s": usage.ru_utime if usage else None,
        "sys_s": usage.ru_stime if usage else None,
        "rss_kb": usage.ru_maxrss if usage else None,
        "exit_code": process.returncode,
        "timed_out": timed_out,
    }


def run_once(
    lock: Path,
    cores: str,
    binary: Path,
    image: Path,
    cycles: int | None,
    run_dir: Path,
    timeout: float,
    env: dict[str, str] | None = None,
    uart_from_stderr: bool = False,
) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    uart_path = run_dir / "uart.bin"
    stdout_path = run_dir / "stdout.raw"
    stderr_path = run_dir / "stderr.raw"
    argv = [str(binary), str(image)]
    if cycles is not None:
        argv.append(str(cycles))
    if not uart_from_stderr:
        argv += ["--uart-out", str(uart_path)]
    raw = run_locked(lock, cores, argv, stdout_path, stderr_path, timeout, env)
    stderr = stderr_path.read_bytes() if stderr_path.is_file() else b""
    stdout = stdout_path.read_bytes() if stdout_path.is_file() else b""
    if uart_from_stderr:
        uart = stderr
        marker = b"HIT " in stdout or b"GSIM_PROTO timeout" in stdout
        meta_blob = stdout if marker else stdout + b"\n" + stderr
    else:
        uart = uart_path.read_bytes() if uart_path.is_file() else b""
        meta_blob = stderr
    record = {
        **raw,
        **parse_meta(meta_blob),
        "uart_bytes": len(uart),
        "uart_sha256": sha256_bytes(uart),
        "uart_checksum": fnv1a64(uart),
        "uart_path": str(uart_path),
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "cores": cores,
        "uart": uart,
    }
    record["fields"] = {
        "trap": record["trap"],
        "exit_code": record["exit_code"],
        "halt_pc": record["halt_pc"],
        "halt_code": record["halt_code"],
        "cycles": record["cycles"],
        "uart_bytes": record["uart_bytes"],
        "uart_sha256": record["uart_sha256"],
        "uart_checksum": record["uart_checksum"],
    }
    return record


def text_bytes(binary: Path) -> dict:
    return run_one.text_size(binary)


def verilator_threads_check(
    thread: int, binary: Path, results_dir: Path
) -> dict:
    detail = {
        "thread": thread,
        "binary": str(binary),
        "ok": False,
        "source": None,
        "declared": None,
        "meta_sha256": None,
        "binary_sha256": sha256_file(binary) if binary.is_file() else None,
    }
    if thread == 1:
        expected = sha256_file(DEFAULT_VERILATOR_T1)
        detail["source"] = "reference single-thread build (no --threads flag)"
        detail["declared"] = None
        detail["meta_sha256"] = expected
        detail["ok"] = detail["binary_sha256"] == expected
        return detail
    meta = results_dir / f"t{thread}.build.meta"
    log = results_dir / f"t{thread}.build.log"
    declared = None
    if meta.is_file():
        for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("sha256="):
                detail["meta_sha256"] = line.split("=", 1)[1].strip()
            if line.startswith("verilator_threads="):
                match = THREADS_RE.search(line)
                declared = int(match.group(1)) if match else None
    if declared is None and log.is_file():
        match = THREADS_RE.search(log.read_text(encoding="utf-8", errors="replace"))
        declared = int(match.group(1)) if match else None
    detail["declared"] = declared
    detail["source"] = str(meta if meta.is_file() else log)
    detail["ok"] = (
        declared == thread
        and detail["binary_sha256"] is not None
        and detail["meta_sha256"] == detail["binary_sha256"]
    )
    return detail


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _dig(data, dotted):
    current = data
    for key in dotted.split("."):
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _first(data, paths):
    for path in paths:
        value = _dig(data, path)
        if value is not None:
            return value
    return None


def find_stats(path: Path | None) -> Path | None:
    if path is None:
        return None
    if path.is_dir():
        candidate = path / "stats.json"
        return candidate if candidate.is_file() else None
    return path if path.is_file() else None


def extract_decomposition(stats: dict) -> dict:
    owner = _first(stats, ("mt.owner", "partition.owner", "owner"))
    pass_hist = _first(
        stats,
        ("mt.pass_hist", "mt.pass_histogram", "pass_hist", "pass_histogram"),
    )
    return {
        "threads": _first(stats, ("mt.threads", "threads", "partition.threads")),
        "cross_fields": _first(
            stats, ("mt.cross_fields", "cross_fields", "partition.cross_fields")
        ),
        "cross_pairs": _first(
            stats, ("mt.cross_pairs", "cross_pairs", "partition.cross_pairs")
        ),
        "cross_field_classes": _first(
            stats,
            ("mt.cross_field_classes", "cross_field_classes",
             "partition.cross_field_classes"),
        ),
        "inbox_words": _first(stats, ("mt.n_inbox_words", "n_inbox_words")),
        "inbox_pad": _first(stats, ("mt.n_inbox_pad", "n_inbox_pad")),
        "inbox_live": _first(stats, ("mt.inbox_live", "inbox_live")),
        "exchange": _first(
            stats,
            ("mt.exchange", "mt.exchanges", "mt.counters.exchange",
             "mt.counters.exchanges", "counters.exchange",
             "counters.exchanges", "runtime.exchange", "profile.exchange",
             "exchange", "exchanges"),
        ),
        "fetch_or": _first(
            stats,
            ("mt.fetch_or", "mt.fetch_ors", "mt.rmw", "mt.counters.fetch_or",
             "mt.counters.rmw", "counters.fetch_or", "counters.rmw",
             "runtime.fetch_or", "runtime.rmw", "profile.fetch_or",
             "fetch_or", "rmw"),
        ),
        "pending_line": _first(
            stats,
            ("mt.pending_line", "mt.pending_lines", "mt.pending_line_per_cycle",
             "mt.counters.pending_line", "counters.pending_line",
             "runtime.pending_line", "profile.pending_line",
             "pending_line"),
        ),
        "barrier_ns": _first(
            stats,
            ("mt.barrier_ns", "mt.barrier", "mt.counters.barrier_ns",
             "counters.barrier_ns", "runtime.barrier_ns", "profile.barrier_ns",
             "barrier_ns", "barrier.ns"),
        ),
        "passes": _first(
            stats,
            ("mt.passes", "mt.pass_count", "mt.passes_per_phase",
             "mt.counters.passes", "counters.passes", "runtime.passes",
             "profile.passes", "passes", "pass_count", "passes_per_phase"),
        ),
        "pass_hist": pass_hist or _first(
            stats,
            ("mt.counters.pass_hist", "runtime.pass_hist",
             "profile.pass_hist"),
        ),
        "owner_groups": len(owner) if isinstance(owner, list) else None,
        "absorb": _first(stats, ("mt.absorb", "absorb")),
        "keys": sorted(stats.keys()),
    }


def read_meta(path: Path) -> dict:
    data = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            data[key.strip()] = value.strip()
    return data


def load_meta_any(path: Path) -> dict:
    if not path.is_file():
        return {}
    if path.suffix == ".json":
        data = load_json(path)
        if not isinstance(data, dict):
            return {}
        flat = {}
        for key, value in data.items():
            if isinstance(value, (str, int, float, bool)) or value is None:
                flat[key] = value
        for key in ("binary", "compiler", "model", "partition", "pgo"):
            block = data.get(key)
            if isinstance(block, dict):
                for sub, value in block.items():
                    if isinstance(value, (str, int, float, bool)):
                        flat[f"{key}_{sub}"] = value
        return flat
    return read_meta(path)
