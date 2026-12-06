#!/usr/bin/env python3
"""Compare a Verilator NPC run against a GSIM-style prototype run."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass

TRAP_RE = re.compile(
    r"HIT\s+(GOOD|BAD)\s+TRAP\s+at\s+pc\s*=\s*0x([0-9a-fA-F]+)"
    r"(?:,\s*code\s*=\s*(\d+))?,\s*cycles\s*=\s*(\d+)"
)
FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
CONTROL_LINES = (
    re.compile(rb"^\s*" + re.escape("收到仿真 halt 请求".encode("utf-8")) + rb"\s*$"),
    re.compile(rb"^\s*\[heartbeat\].*$"),
    re.compile(rb"^\s*\[pc-sample\].*$"),
    re.compile(rb"^\s*HIT\s+(GOOD|BAD)\s+TRAP.*$"),
)


@dataclass
class RunRecord:
    outcome: str
    halt_pc: int
    halt_code: int
    cycles: int
    uart: bytes

    def checksum(self) -> str:
        value = FNV_OFFSET
        for byte in self.uart:
            value = ((value ^ byte) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
        return f"{value:016x}"


def clean_uart(raw: bytes) -> bytes:
    kept = []
    for line in raw.splitlines(keepends=True):
        if any(pattern.match(line) for pattern in CONTROL_LINES):
            continue
        kept.append(line)
    return b"".join(kept)


def select_uart(stdout: bytes, stderr: bytes, stdout_match, stderr_match,
                uart_path: str | None, uart_stream: str,
                clean: bool) -> bytes:
    if uart_path is not None:
        with open(uart_path, "rb") as handle:
            return handle.read()
    if uart_stream == "stdout":
        raw = stdout[: stdout_match.start()] if stdout_match else stdout
        return clean_uart(raw) if clean else raw
    if uart_stream == "stderr":
        raw = stderr[: stderr_match.start()] if stderr_match else stderr
        return clean_uart(raw) if clean else raw
    out_raw = stdout[: stdout_match.start()] if stdout_match else stdout
    err_raw = stderr[: stderr_match.start()] if stderr_match else stderr
    out_clean = clean_uart(out_raw) if clean else out_raw
    err_clean = clean_uart(err_raw) if clean else err_raw
    if out_clean:
        return out_clean
    return err_clean


def parse_run(stdout: bytes, stderr: bytes, uart_path: str | None = None,
              uart_stream: str = "auto", *, clean: bool = True) -> RunRecord:
    stdout_text = stdout.decode("latin-1")
    stderr_text = stderr.decode("latin-1")
    stdout_match = TRAP_RE.search(stdout_text)
    stderr_match = TRAP_RE.search(stderr_text)
    match = stdout_match or stderr_match
    if match is None:
        raise ValueError("no HIT GOOD/BAD TRAP line found")
    uart = select_uart(stdout, stderr, stdout_match, stderr_match,
                       uart_path, uart_stream, clean)
    outcome = match.group(1)
    halt_pc = int(match.group(2), 16)
    if match.group(3) is not None:
        halt_code = int(match.group(3))
    else:
        halt_code = 0 if outcome == "GOOD" else -1
    cycles = int(match.group(4))
    return RunRecord(outcome, halt_pc, halt_code, cycles, uart)


def run_command(command: str, image: str, timeout: float | None) -> tuple[bytes, bytes]:
    full = f"{command} {shlex.quote(image)}"
    result = subprocess.run(
        full, shell=True, capture_output=True, timeout=timeout, check=False
    )
    return result.stdout, result.stderr


def compare_runs(expected: RunRecord, actual: RunRecord,
                 *, ignore_cycles: bool = False,
                 cycle_tolerance: int = 0) -> list[str]:
    errors: list[str] = []
    if expected.outcome != actual.outcome:
        errors.append(
            f"outcome: expected={expected.outcome} actual={actual.outcome}"
        )
    if expected.halt_pc != actual.halt_pc:
        errors.append(
            f"halt_pc: expected=0x{expected.halt_pc:x} actual=0x{actual.halt_pc:x}"
        )
    if expected.halt_code != actual.halt_code:
        errors.append(
            f"halt_code: expected={expected.halt_code} actual={actual.halt_code}"
        )
    if len(expected.uart) != len(actual.uart):
        errors.append(
            f"uart_length: expected={len(expected.uart)} actual={len(actual.uart)}"
        )
    limit = min(len(expected.uart), len(actual.uart))
    for index in range(limit):
        if expected.uart[index] != actual.uart[index]:
            errors.append(
                "uart_byte: "
                f"offset={index} expected=0x{expected.uart[index]:02x} "
                f"actual=0x{actual.uart[index]:02x}"
            )
            break
    expected_sum = expected.checksum()
    actual_sum = actual.checksum()
    if expected_sum != actual_sum:
        errors.append(
            f"uart_checksum: expected={expected_sum} actual={actual_sum}"
        )
    if not ignore_cycles:
        difference = abs(expected.cycles - actual.cycles)
        if difference > cycle_tolerance:
            errors.append(
                f"cycles: expected={expected.cycles} actual={actual.cycles} "
                f"tolerance={cycle_tolerance}"
            )
    return errors


def describe(name: str, record: RunRecord) -> str:
    return (
        f"{name}: outcome={record.outcome} halt_pc=0x{record.halt_pc:x} "
        f"halt_code={record.halt_code} cycles={record.cycles} "
        f"uart_len={len(record.uart)} uart_checksum={record.checksum()}"
    )


def load_run_json(path: str, candidate: str | None = None) -> RunRecord:
    with open(path, "r", encoding="utf-8") as handle:
        document = json.load(handle)
    runs = document.get("runs")
    if runs is None:
        candidates = document.get("candidates") or {}
        if candidate is not None and candidate in candidates:
            runs = candidates[candidate].get("runs")
        elif len(candidates) == 1:
            runs = next(iter(candidates.values())).get("runs")
        else:
            available = ", ".join(sorted(candidates)) or "<none>"
            raise ValueError(
                f"{path}: no top-level runs; choose --*-candidate from {available}"
            )
    if not runs:
        raise ValueError(f"{path}: no runs")
    base = os.path.dirname(os.path.abspath(path))
    records = []
    for run in runs:
        trap = run.get("trap")
        halt_pc = run.get("halt_pc")
        halt_code = run.get("halt_code")
        cycles = run.get("cycles")
        if trap is None or halt_pc is None or halt_code is None or cycles is None:
            raise ValueError(f"{path}: incomplete run record")
        uart = b""
        uart_path = run.get("uart_path")
        if uart_path:
            if not os.path.isabs(uart_path):
                uart_path = os.path.join(base, uart_path)
            with open(uart_path, "rb") as handle:
                uart = handle.read()
        records.append(
            RunRecord(trap.upper(), int(halt_pc), int(halt_code), int(cycles), uart)
        )
    first = records[0]
    for record in records[1:]:
        if record != first:
            raise ValueError(f"{path}: repeated runs disagree")
    return first


def load_from_args(args: argparse.Namespace, prefix: str) -> RunRecord:
    run_path = getattr(args, prefix + "_run")
    if run_path:
        return load_run_json(run_path, getattr(args, prefix + "_candidate"))
    log_path = getattr(args, prefix + "_log")
    uart_path = getattr(args, prefix + "_uart")
    uart_stream = getattr(args, prefix + "_uart_stream")
    stdout_path = getattr(args, prefix + "_stdout")
    stderr_path = getattr(args, prefix + "_stderr")
    if stdout_path:
        with open(stdout_path, "rb") as handle:
            stdout = handle.read()
        stderr = b""
        if stderr_path:
            with open(stderr_path, "rb") as handle:
                stderr = handle.read()
        return parse_run(stdout, stderr, uart_path, uart_stream, clean=True)
    if log_path:
        with open(log_path, "rb") as handle:
            raw = handle.read()
        return parse_run(raw, b"", uart_path, "stdout", clean=True)
    command = getattr(args, prefix + "_cmd")
    if not command:
        raise ValueError(
            f"need --{prefix}-run, --{prefix}-log, --{prefix}-stdout or "
            f"--{prefix}-cmd"
        )
    stdout, stderr = run_command(command, args.image, args.timeout)
    return parse_run(stdout, stderr, uart_path, uart_stream, clean=True)


def self_test() -> int:
    baseline_good = (
        b"uart-one uart-two\n"
        b"\xe6\x94\xb6\xe5\x88\xb0\xe4\xbb\xbf\xe7\x9c\x9f halt \xe8\xaf\xb7\xe6\xb1\x82\n"
        b"HIT GOOD TRAP at pc = 0x80000010, cycles = 1234, "
        b"instructions = 100, ipc = 0.0810\n"
    )
    record = parse_run(baseline_good, b"uart-one uart-two\n")
    if record.outcome != "GOOD" or record.halt_pc != 0x80000010:
        return 1
    if record.cycles != 1234 or record.uart != b"uart-one uart-two\n":
        return 1
    baseline_bad_stdout = b"\xe6\x94\xb6\xe5\x88\xb0\xe4\xbb\xbf\xe7\x9c\x9f halt \xe8\xaf\xb7\xe6\xb1\x82\n"
    baseline_bad_stderr = (
        b"abc"
        b"HIT BAD TRAP at pc = 0x00000004, code = 3, cycles = 9\n"
    )
    record_bad = parse_run(baseline_bad_stdout, baseline_bad_stderr)
    if record_bad.outcome != "BAD" or record_bad.halt_code != 3:
        return 1
    if record_bad.uart != b"abc":
        return 1
    proto_good = b"proto uart\nHIT GOOD TRAP at pc = 0x80000010, cycles = 7\n"
    record_proto = parse_run(proto_good, b"")
    if record_proto.uart != b"proto uart\n" or record_proto.cycles != 7:
        return 1
    errors = compare_runs(record, record)
    if errors:
        return 1
    wrong = RunRecord("GOOD", 0x80000011, 0, 1234, b"uart-one uart-two\n")
    if not compare_runs(record, wrong):
        return 1
    wrong_uart = RunRecord("GOOD", 0x80000010, 0, 1234, b"uart-one uart-thr\n")
    if not compare_runs(record, wrong_uart):
        return 1
    if compare_runs(record, wrong, ignore_cycles=True)[0].startswith("cycles"):
        return 1
    with tempfile.TemporaryDirectory() as work:
        uart_path = os.path.join(work, "uart.txt")
        with open(uart_path, "wb") as handle:
            handle.write(b"uart-one uart-two\n")
        run = {
            "trap": "good",
            "halt_pc": 0x80000010,
            "halt_code": 0,
            "cycles": 1234,
            "uart_path": uart_path,
        }
        run_path = os.path.join(work, "run.json")
        with open(run_path, "w", encoding="utf-8") as handle:
            json.dump({"runs": [run, dict(run)]}, handle)
        if load_run_json(run_path) != record:
            return 1
        with open(run_path, "w", encoding="utf-8") as handle:
            json.dump({"runs": [run, dict(run, cycles=1)]}, handle)
        try:
            load_run_json(run_path)
            return 1
        except ValueError:
            pass
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", help="image passed to both commands")
    parser.add_argument("--verilator-cmd", help="baseline command")
    parser.add_argument("--proto-cmd", help="prototype command")
    parser.add_argument("--verilator-log", help="combined baseline log")
    parser.add_argument("--proto-log", help="combined prototype log")
    parser.add_argument("--verilator-run", help="G3 run_one or A/B JSON")
    parser.add_argument("--proto-run", help="G3 run_one or A/B JSON")
    parser.add_argument("--verilator-candidate", default="baseline")
    parser.add_argument("--proto-candidate", default="gsim")
    parser.add_argument("--verilator-stdout")
    parser.add_argument("--verilator-stderr")
    parser.add_argument("--proto-stdout")
    parser.add_argument("--proto-stderr")
    parser.add_argument("--verilator-uart", help="raw baseline UART bytes")
    parser.add_argument("--proto-uart", help="raw prototype UART bytes")
    for prefix in ("verilator", "proto"):
        parser.add_argument(
            f"--{prefix}-uart-stream",
            choices=("auto", "stdout", "stderr"),
            default="stderr" if prefix == "verilator" else "stdout",
        )
    parser.add_argument("--ignore-cycles", action="store_true")
    parser.add_argument("--cycle-tolerance", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv[1:])

    if args.self_test:
        if self_test() != 0:
            print("NPC checker self-test FAILED", file=sys.stderr)
            return 1
        print("NPC checker self-test PASSED")
        return 0

    if (args.verilator_cmd or args.proto_cmd) and not args.image:
        print("--image is required with --*-cmd", file=sys.stderr)
        return 2
    try:
        expected = load_from_args(args, "verilator")
        actual = load_from_args(args, "proto")
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2

    print(describe("verilator", expected))
    print(describe("proto", actual))
    errors = compare_runs(
        expected,
        actual,
        ignore_cycles=args.ignore_cycles,
        cycle_tolerance=args.cycle_tolerance,
    )
    if errors:
        print("MISMATCH")
        for error in errors:
            print(f"  {error}")
        return 1
    print("MATCH")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
