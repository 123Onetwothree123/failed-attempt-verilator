#!/usr/bin/env python3
"""Run one simulator command on one image and capture reproducible metrics."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import resource
import shlex
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "gsim-sv-bench-run-one-v1"
CHECKSUM_DOMAIN = b"gsim-sv-bench-v1\0"

HARNESS_PREFIXES = (
    "现在指定了镜像文件",
    "文件加载了:",
    "收到仿真 halt 请求",
    "数字集成电路计算机体系结构性能计数器",
    "仿真超时",
    "镜像加载失败",
    "last trap cause",
    "[pc-sample]",
)

HIT_RE = re.compile(r"HIT\s+(GOOD|BAD)\s+TRAP")
CYCLES_RE = re.compile(r"cycles\s*=\s*([0-9][0-9,]*)")
PC_RE = re.compile(r"at\s+pc\s*=\s*0x([0-9a-fA-F]+)")
CODE_RE = re.compile(r"code\s*=\s*([0-9]+)")
INSTR_RE = re.compile(r"instructions\s*=\s*([0-9][0-9,]*)")
IPC_RE = re.compile(r"ipc\s*=\s*([0-9]*\.?[0-9]+)")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_elf(image: Path, explicit: str | None) -> Path | None:
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.is_file() else None
    if image.suffix == ".elf":
        return image if image.is_file() else None
    candidate = image.with_suffix(".elf")
    return candidate if candidate.is_file() else None


def text_size(elf: Path | None) -> dict:
    if elf is None:
        return {"elf": None, "text_bytes": None, "source": None}
    try:
        proc = subprocess.run(
            ["readelf", "-S", "-W", str(elf)],
            check=True,
            capture_output=True,
            text=True,
        )
        for line in proc.stdout.splitlines():
            if re.search(r"\]\s+\.text\s+", line):
                fields = line.split()
                for index, field in enumerate(fields):
                    if field == ".text":
                        size_hex = fields[index + 4]
                        return {
                            "elf": str(elf),
                            "text_bytes": int(size_hex, 16),
                            "source": "readelf -S .text Size",
                        }
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
        pass
    try:
        proc = subprocess.run(
            ["size", "-A", str(elf)],
            check=True,
            capture_output=True,
            text=True,
        )
        for line in proc.stdout.splitlines():
            fields = line.split()
            if fields and fields[0] == ".text":
                return {
                    "elf": str(elf),
                    "text_bytes": int(fields[1]),
                    "source": "size -A .text",
                }
    except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
        pass
    return {"elf": str(elf), "text_bytes": None, "source": None}


def resolve_sim_exe(command: list[str], explicit: str | None) -> Path | None:
    if explicit:
        candidate = Path(explicit)
        return candidate if candidate.is_file() else None
    wrappers = {"taskset", "env", "time", "flock", "bash", "sh", "nice", "stdbuf"}
    for token in command:
        if token.startswith("-") or "=" in token and "/" not in token:
            continue
        if Path(token).name in wrappers:
            continue
        candidate = Path(token)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        found = shutil.which(token)
        if found:
            resolved = Path(found).resolve()
            if resolved.name not in wrappers:
                return resolved
    return None


def model_source_size(model_dir: Path | None) -> dict:
    if model_dir is None:
        return {"dir": None, "glob": "*.cpp", "files": 0, "bytes": 0}
    model_dir = model_dir.resolve()
    files = sorted(model_dir.glob("*.cpp")) if model_dir.is_dir() else []
    return {
        "dir": str(model_dir),
        "glob": "*.cpp",
        "files": len(files),
        "bytes": sum(path.stat().st_size for path in files),
    }



def expand_command(command: list[str], image: Path, elf: Path | None) -> list[str]:
    expanded: list[str] = []
    used_image = False
    for token in command:
        if "{image}" in token:
            token = token.replace("{image}", str(image))
            used_image = True
        if "{elf}" in token:
            token = token.replace("{elf}", str(elf) if elf else "")
        expanded.append(token)
    if not used_image:
        expanded.append(str(image))
    return expanded


def extract_meta(stdout: bytes, stderr: bytes) -> dict:
    text_out = stdout.decode("utf-8", errors="replace")
    text_err = stderr.decode("utf-8", errors="replace")

    def find(pattern: re.Pattern[str], *texts: str) -> re.Match[str] | None:
        for text in texts:
            match = pattern.search(text)
            if match:
                return match
        return None

    trap = find(HIT_RE, text_out, text_err)
    cycles_match = find(CYCLES_RE, text_out, text_err)
    pc_match = find(PC_RE, text_out, text_err)
    code_match = find(CODE_RE, text_out, text_err)
    instr_match = find(INSTR_RE, text_out, text_err)
    ipc_match = find(IPC_RE, text_out, text_err)

    halt_code = None
    if trap is not None and trap.group(1) == "GOOD":
        halt_code = 0
    elif code_match is not None:
        halt_code = int(code_match.group(1))

    halt_pc = int(pc_match.group(1), 16) if pc_match else None
    cycles = int(cycles_match.group(1).replace(",", "")) if cycles_match else None

    return {
        "trap": trap.group(1).lower() if trap else None,
        "cycles": cycles,
        "halt_pc": halt_pc,
        "halt_pc_hex": f"0x{halt_pc:016x}" if halt_pc is not None else None,
        "halt_code": halt_code,
        "instructions": (
            int(instr_match.group(1).replace(",", "")) if instr_match else None
        ),
        "ipc": float(ipc_match.group(1)) if ipc_match else None,
    }


def pick_uart_stream(stdout: bytes, stderr: bytes, requested: str) -> str:
    if requested in ("stdout", "stderr"):
        return requested
    marker = b"Running MicroBench"
    if marker in stdout:
        return "stdout"
    if marker in stderr:
        return "stderr"
    if b"HIT GOOD TRAP" in stdout and marker not in stderr:
        return "stdout"
    return "stderr"


def extract_uart(data: bytes) -> bytes:
    text = data.decode("utf-8", errors="replace")
    marker = "======= Running MicroBench"
    if marker in text:
        start = text.index(marker)
        tail = text[start:]
        line_starts = [
            index
            for index, line in enumerate(tail.splitlines(keepends=True))
            if re.search(r"(MicroBench\s+(PASS|FAIL)|Total\s+time:)", line)
        ]
        if line_starts:
            lines = tail.splitlines(keepends=True)
            end = sum(len(line) for line in lines[: line_starts[-1] + 1])
            return tail[:end].encode("utf-8")
        return tail.encode("utf-8")

    kept: list[str] = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if HIT_RE.search(stripped):
            continue
        if any(stripped.startswith(prefix) for prefix in HARNESS_PREFIXES):
            continue
        kept.append(line)
    return "".join(kept).encode("utf-8")


def combined_checksum(
    uart: bytes, halt_pc: int | None, halt_code: int | None, cycles: int | None
) -> str | None:
    if halt_pc is None or halt_code is None or cycles is None:
        return None
    digest = hashlib.sha256()
    digest.update(CHECKSUM_DOMAIN)
    digest.update(b"uart\0")
    digest.update(uart)
    digest.update(b"\0halt_pc\0")
    digest.update(struct.pack(">Q", halt_pc))
    digest.update(b"\0halt_code\0")
    digest.update(struct.pack(">Q", halt_code))
    digest.update(b"\0cycles\0")
    digest.update(struct.pack(">Q", cycles))
    digest.update(b"\0")
    return digest.hexdigest()


def run_command(
    command: list[str], cpus: str | None, timeout: float | None, env: dict[str, str]
) -> dict:
    invoked = list(command)
    if cpus:
        invoked = ["taskset", "-c", cpus] + invoked
    started = time.monotonic()
    usage_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    process = subprocess.Popen(
        invoked,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = process.communicate()
    wall = time.monotonic() - started
    usage_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "invoked": invoked,
        "wall_s": wall,
        "user_s": usage_after.ru_utime - usage_before.ru_utime,
        "sys_s": usage_after.ru_stime - usage_before.ru_stime,
        "exit_code": process.returncode,
        "timed_out": timed_out,
        "stdout": stdout,
        "stderr": stderr,
    }


def run_sim(
    name: str,
    image: Path,
    command: list[str],
    *,
    runs: int = 1,
    cpus: str | None = "2",
    timeout: float | None = None,
    out_dir: Path | None = None,
    elf: Path | None = None,
    uart_stream: str = "auto",
    env_extra: dict[str, str] | None = None,
    sim_exe: Path | None = None,
    model_dir: Path | None = None,
) -> dict:
    image = image.resolve()
    if elf is not None:
        elf = elf.resolve()
    image_sha = sha256_file(image)
    expanded = expand_command(command, image, elf)
    resolved_exe = resolve_sim_exe(expanded, str(sim_exe) if sim_exe else None)
    sim_text = text_size(resolved_exe)
    if resolved_exe is not None:
        sim_text["sha256"] = sha256_file(resolved_exe)
    image_text = text_size(elf)
    model_source = model_source_size(model_dir)
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)

    if out_dir is None:
        out_dir = Path("bench") / "results" / "one"
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    per_run: list[dict] = []
    for index in range(1, runs + 1):
        raw = run_command(expanded, cpus, timeout, env)
        stdout = raw["stdout"]
        stderr = raw["stderr"]
        stream = pick_uart_stream(stdout, stderr, uart_stream)
        uart_data = extract_uart(stdout if stream == "stdout" else stderr)
        meta = extract_meta(stdout, stderr)

        run_dir = out_dir / f"{name}_run{index}"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "stdout.raw").write_bytes(stdout)
        (run_dir / "stderr.raw").write_bytes(stderr)
        (run_dir / "uart.txt").write_bytes(uart_data)

        record = {
            "index": index,
            **meta,
            "wall_s": raw["wall_s"],
            "user_s": raw["user_s"],
            "sys_s": raw["sys_s"],
            "exit_code": raw["exit_code"],
            "timed_out": raw["timed_out"],
            "uart_stream": stream,
            "uart_sha256": sha256_bytes(uart_data),
            "uart_bytes": len(uart_data),
            "stdout_sha256": sha256_bytes(stdout),
            "stderr_sha256": sha256_bytes(stderr),
            "stdout_bytes": len(stdout),
            "stderr_bytes": len(stderr),
            "combined_sha256": combined_checksum(
                uart_data, meta["halt_pc"], meta["halt_code"], meta["cycles"]
            ),
            "stdout_path": str(run_dir / "stdout.raw"),
            "stderr_path": str(run_dir / "stderr.raw"),
            "uart_path": str(run_dir / "uart.txt"),
        }
        per_run.append(record)

    def stat(key: str) -> dict:
        values = [run[key] for run in per_run if run.get(key) is not None]
        if not values:
            return {"median": None, "min": None, "max": None}
        return {
            "median": statistics.median(values),
            "min": min(values),
            "max": max(values),
        }

    return {
        "schema": SCHEMA,
        "name": name,
        "created": datetime.now(timezone.utc).isoformat(),
        "image": {
            "path": str(image),
            "sha256": image_sha,
            "bytes": image.stat().st_size,
        },
        "sim_exe": sim_text,
        "image_text": image_text,
        "model_source": model_source,
        "command": expanded,
        "cpus": cpus,
        "runs_requested": runs,
        "uart_stream": uart_stream,
        "runs": per_run,
        "summary": {
            "wall_s": stat("wall_s"),
            "user_s": stat("user_s"),
            "sys_s": stat("sys_s"),
            "cycles": stat("cycles"),
        },
        "output_dir": str(out_dir),
    }


def print_report(result: dict) -> None:
    print(f"simulator: {result['name']}")
    print(f"image:     {result['image']['path']}  sha256={result['image']['sha256']}")
    sim_text = result["sim_exe"]
    if sim_text["text_bytes"] is not None:
        print(f"sim .text: {sim_text['text_bytes']} bytes ({sim_text['elf']})")
    model = result["model_source"]
    if model["dir"]:
        print(f"model src: {model['bytes']} bytes in {model['files']} *.cpp ({model['dir']})")
    image_text = result.get("image_text") or {}
    if image_text.get("text_bytes") is not None:
        print(f"image .text: {image_text['text_bytes']} bytes ({image_text['elf']})")
    for run in result["runs"]:
        trap = run["trap"] or "NO-TRAP"
        print(
            f"  run {run['index']}: wall={run['wall_s']:.3f}s "
            f"user={run['user_s']:.3f}s cycles={run['cycles']} {trap} "
            f"pc={run['halt_pc_hex']} uart={run['uart_sha256'][:16]} "
            f"exit={run['exit_code']}"
        )
    summary = result["summary"]
    if summary["wall_s"]["median"] is not None:
        wall = summary["wall_s"]
        print(
            f"  wall median={wall['median']:.3f}s min={wall['min']:.3f}s "
            f"max={wall['max']:.3f}s"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--elf", default=None)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--cpus", default="2")
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--uart-stream", choices=("auto", "stdout", "stderr"), default="auto")
    parser.add_argument("--sim-exe", default=None)
    parser.add_argument("--model-dir", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("missing simulator command after --")

    elf = resolve_elf(args.image, args.elf)
    result = run_sim(
        args.name,
        args.image,
        command,
        runs=args.repeat,
        cpus=args.cpus,
        timeout=args.timeout,
        out_dir=args.out_dir,
        elf=elf,
        uart_stream=args.uart_stream,
        sim_exe=Path(args.sim_exe) if args.sim_exe else None,
        model_dir=args.model_dir,
    )
    print_report(result)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2) + "\n")
        print(f"json: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
