#!/usr/bin/env python3
"""Differential harness: Verilator against the IR model for tests/sv cases."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any

import irs

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIFF = os.path.join(REPO, "tests", "diff")
SV_DIR = os.path.join(REPO, "tests", "sv")
CASE_DIR = os.path.join(DIFF, "cases")
FIXTURE_DIR = os.path.join(DIFF, "fixtures")
BUILD_DIR = os.path.join(REPO, "build", "diff")
VERILATOR = os.environ.get("VERILATOR_BIN", "/home/abc/verilator/bin/verilator")
BUILD_LOCK = os.environ.get("G4_BUILD_LOCK", "/home/abc/gsim-probe/build.lock")
LINE_RE = re.compile(r"^(\d+)\s+(.*)$")
FIELD_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(-?\d+)")


class HarnessError(RuntimeError):
    pass


def check_memory() -> None:
    result = subprocess.run(["free", "-g"], capture_output=True, text=True, check=True)
    for line in result.stdout.splitlines():
        if line.startswith("Mem:"):
            available = int(line.split()[6])
            if available < 6:
                raise HarnessError(
                    f"available memory {available} GB is below the 6 GB floor"
                )
            return
    raise HarnessError("could not parse free -g")


def parse_line(line: str) -> tuple[int, dict[str, int]]:
    match = LINE_RE.match(line.strip())
    if not match:
        raise HarnessError(f"bad comparison line: {line!r}")
    cycle = int(match.group(1))
    fields = match.group(2)
    values = {name: int(value) for name, value in FIELD_RE.findall(fields)}
    if not values:
        raise HarnessError(f"no fields in comparison line: {line!r}")
    return cycle, values


def format_values(cycle: int, values: dict[str, int]) -> str:
    fields = " ".join(f"{name}={values[name]}" for name in sorted(values))
    return f"{cycle} {fields}"


def load_case(name: str) -> tuple[dict[str, Any], str]:
    case_path = os.path.join(CASE_DIR, name + ".json")
    if not os.path.isfile(case_path):
        raise HarnessError(f"missing case metadata {case_path}")
    with open(case_path, "r", encoding="utf-8") as handle:
        case = json.load(handle)
    case["name"] = name
    fixture_path = os.path.join(FIXTURE_DIR, name + ".ir.json")
    if not os.path.isfile(fixture_path):
        raise HarnessError(f"missing IR fixture {fixture_path}")
    return case, fixture_path


def generate_testbench(case: dict[str, Any], model: irs.Model) -> str:
    top = case["top"]
    inputs = sorted(model.input_widths())
    compare = sorted(case["compare"])
    for name in compare:
        var = model.by_name.get(name)
        if var is None:
            raise HarnessError(f"case {case['name']}: compare output {name} missing")
        if var["width"] > 32:
            raise HarnessError(
                f"case {case['name']}: output {name} wider than the 32-bit harness"
            )
    for name in inputs:
        if model.by_name[name]["width"] > 32:
            raise HarnessError(
                f"case {case['name']}: input {name} wider than the 32-bit harness"
            )
    lines: list[str] = []
    lines.append('#include "V%s.h"' % top)
    lines.append('#include "verilated.h"')
    lines.append("#include <cstdint>")
    lines.append("#include <cstdio>")
    lines.append("#include <iostream>")
    lines.append("#include <string>")
    lines.append("int main(int argc, char **argv) {")
    lines.append("  VerilatedContext context;")
    lines.append("  context.commandArgs(argc, argv);")
    lines.append(f"  V{top} *dut = new V{top};")
    lines.append("  std::string header;")
    lines.append("  std::getline(std::cin, header);")
    lines.append("  std::uint64_t cycle = 0;")
    lines.append("  while (true) {")
    decls = ", ".join(f"in_{name}" for name in inputs)
    lines.append(f"    unsigned long long {decls};")
    reads = " >> ".join(f"in_{name}" for name in inputs)
    lines.append(f"    if (!(std::cin >> {reads})) break;")
    for name in inputs:
        lines.append(f"    dut->{name} = static_cast<CData>(in_{name});")
    lines.append("    dut->clock = 0;")
    lines.append("    dut->eval();")
    lines.append("    dut->clock = 1;")
    lines.append("    dut->eval();")
    for name in compare:
        lines.append(f"    std::uint64_t out_{name} = dut->{name};")
    fmt = " ".join(f"{name}=%llu" for name in compare)
    args = ", ".join(f"out_{name}" for name in compare)
    lines.append(
        f'    std::printf("%llu {fmt}\\n", static_cast<unsigned long long>(cycle), {args});'
    )
    lines.append("    ++cycle;")
    lines.append("  }")
    lines.append("  dut->final();")
    lines.append("  delete dut;")
    lines.append("  return 0;")
    lines.append("}")
    return "\n".join(lines) + "\n"


def run_locked(command: list[str], *, cwd: str | None = None,
               stdin_path: str | None = None) -> subprocess.CompletedProcess:
    locked = ["flock", BUILD_LOCK] + command
    stdin_handle = open(stdin_path, "r", encoding="utf-8") if stdin_path else None
    try:
        return subprocess.run(
            locked,
            cwd=cwd,
            stdin=stdin_handle,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        if stdin_handle is not None:
            stdin_handle.close()


def write_trace(case: dict[str, Any], model: irs.Model,
                path: str) -> list[dict[str, int]]:
    rows = irs.build_trace(case, model)
    inputs = sorted(model.input_widths())
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("# " + " ".join(inputs) + "\n")
        for row in rows:
            handle.write(" ".join(str(row[name]) for name in inputs) + "\n")
    return rows


def build_verilator(case: dict[str, Any], model: irs.Model,
                    work: str) -> str:
    os.makedirs(work, exist_ok=True)
    tb_path = os.path.join(work, "tb.cpp")
    with open(tb_path, "w", encoding="utf-8") as handle:
        handle.write(generate_testbench(case, model))
    obj_dir = os.path.join(work, "obj")
    sv_path = os.path.join(SV_DIR, case["sv"])
    if not os.path.isfile(sv_path):
        raise HarnessError(f"missing SV source {sv_path}")
    command = [
        VERILATOR,
        "--cc",
        "--exe",
        "--build",
        "-j",
        "2",
        "--top-module",
        case["top"],
        "--Mdir",
        obj_dir,
        "--x-assign",
        "0",
        "--x-initial",
        "0",
        "-Wno-fatal",
        "-CFLAGS",
        "-O2",
        "-o",
        "sim",
        sv_path,
        tb_path,
    ]
    result = run_locked(command, cwd=work)
    if result.returncode != 0:
        raise HarnessError(
            f"case {case['name']}: Verilator build failed\n{result.stdout}\n{result.stderr}"
        )
    return os.path.join(obj_dir, "sim")


def run_verilator(exe: str, trace_path: str) -> list[str]:
    result = subprocess.run(
        [exe], stdin=open(trace_path, "r", encoding="utf-8"),
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise HarnessError(
            f"Verilator model failed: {result.returncode}\n{result.stdout}\n{result.stderr}"
        )
    return [line for line in result.stdout.splitlines() if line.strip()]


def compare(case_name: str, expected_lines: list[str],
            actual_lines: list[str]) -> str | None:
    if len(expected_lines) != len(actual_lines):
        return (
            f"MISMATCH case={case_name} cycle=count "
            f"expected={len(expected_lines)} actual={len(actual_lines)}"
        )
    for expected_line, actual_line in zip(expected_lines, actual_lines):
        expected_cycle, expected = parse_line(expected_line)
        actual_cycle, actual = parse_line(actual_line)
        if expected_cycle != actual_cycle:
            return (
                f"MISMATCH case={case_name} cycle={expected_cycle} signal=cycle "
                f"expected={expected_cycle} actual={actual_cycle}"
            )
        for name in sorted(set(expected) | set(actual)):
            if name not in expected:
                return (
                    f"MISMATCH case={case_name} cycle={expected_cycle} "
                    f"signal={name} expected=<missing> actual={actual[name]}"
                )
            if name not in actual:
                return (
                    f"MISMATCH case={case_name} cycle={expected_cycle} "
                    f"signal={name} expected={expected[name]} actual=<missing>"
                )
            if expected[name] != actual[name]:
                report = (
                    f"MISMATCH case={case_name} cycle={expected_cycle} "
                    f"signal={name} expected={expected[name]} actual={actual[name]}"
                )
                report += f"\n  expected: {format_values(expected_cycle, expected)}"
                report += f"\n  actual:   {format_values(actual_cycle, actual)}"
                return report
    return None


def run_with_g1_g2(case: dict[str, Any], trace_path: str,
                   work: str) -> list[str]:
    g1 = os.environ.get("G4_G1_CMD")
    g2 = os.environ.get("G4_G2_CMD")
    if not g1 or not g2:
        raise HarnessError(
            "default mode needs G4_G1_CMD and G4_G2_CMD; "
            "pass --no-g1-g2 to check the checked-in fixtures"
        )
    os.makedirs(work, exist_ok=True)
    ir_path = os.path.join(work, "case.ir.json")
    sv_path = os.path.join(SV_DIR, case["sv"])
    g1_command = g1.format(
        sv=sv_path, ir=ir_path, top=case["top"], case=case["name"],
        compare=",".join(sorted(case["compare"])),
    )
    result = subprocess.run(g1_command, shell=True, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.isfile(ir_path):
        raise HarnessError(
            f"G1 failed for {case['name']}\n{result.stdout}\n{result.stderr}"
        )
    model_path = os.path.join(work, "model")
    g2_command = g2.format(
        ir=ir_path, model=model_path, work=work, top=case["top"],
        case=case["name"], compare=",".join(sorted(case["compare"])),
    )
    result = subprocess.run(g2_command, shell=True, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.isfile(model_path):
        raise HarnessError(
            f"G2 failed for {case['name']}\n{result.stdout}\n{result.stderr}"
        )
    result = subprocess.run(
        [model_path, trace_path], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise HarnessError(
            f"G2 model failed for {case['name']}\n{result.stdout}\n{result.stderr}"
        )
    return [line for line in result.stdout.splitlines() if line.strip()]


def run_case(name: str, *, no_g1_g2: bool, keep: bool) -> bool:
    case, fixture_path = load_case(name)
    if no_g1_g2:
        model = irs.load(fixture_path)
    else:
        model = None
    work = os.path.join(BUILD_DIR, name)
    if os.path.isdir(work) and not keep:
        shutil.rmtree(work)
    os.makedirs(work, exist_ok=True)
    if model is None:
        trace_path = os.path.join(work, "trace.txt")
        fixture_model = irs.load(fixture_path)
        rows = irs.build_trace(case, fixture_model)
        inputs = sorted(fixture_model.input_widths())
        with open(trace_path, "w", encoding="utf-8") as handle:
            handle.write("# " + " ".join(inputs) + "\n")
            for row in rows:
                handle.write(" ".join(str(row[n]) for n in inputs) + "\n")
        expected = run_with_g1_g2(case, trace_path, work)
    else:
        trace_path = os.path.join(work, "trace.txt")
        rows = write_trace(case, model, trace_path)
        expected = irs.run_trace(model, rows, case["compare"])
    exe = build_verilator(case, model or irs.load(fixture_path), work)
    actual = run_verilator(exe, trace_path)
    with open(os.path.join(work, "expected.txt"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(expected) + "\n")
    with open(os.path.join(work, "actual.txt"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(actual) + "\n")
    mismatch = compare(name, actual, expected)
    if mismatch is not None:
        print(mismatch)
        return False
    print(f"PASS case={name} cycles={len(actual)} outputs={len(case['compare'])}")
    return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-g1-g2", action="store_true",
                        help="compare Verilator against the checked-in IR fixtures")
    parser.add_argument("--case", action="append", default=[],
                        help="case name; may be repeated")
    parser.add_argument("--keep", action="store_true",
                        help="keep build products under build/diff/<case>")
    parser.add_argument("--list", action="store_true", help="list case names")
    args = parser.parse_args(argv[1:])

    names = sorted(
        path[:-5] for path in os.listdir(CASE_DIR) if path.endswith(".json")
    )
    if args.list:
        for name in names:
            print(name)
        return 0
    selected = args.case or names
    unknown = [name for name in selected if name not in names]
    if unknown:
        print(f"unknown case(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    try:
        check_memory()
    except HarnessError as error:
        print(f"STOP {error}", file=sys.stderr)
        return 2
    if not args.no_g1_g2:
        if not os.environ.get("G4_G1_CMD") or not os.environ.get("G4_G2_CMD"):
            print(
                "default mode needs G4_G1_CMD and G4_G2_CMD; "
                "pass --no-g1-g2 to check the checked-in fixtures",
                file=sys.stderr,
            )
            return 2
    failures = 0
    for name in selected:
        try:
            ok = run_case(name, no_g1_g2=args.no_g1_g2, keep=args.keep)
        except HarnessError as error:
            print(f"ERROR case={name}: {error}", file=sys.stderr)
            ok = False
        if not ok:
            failures += 1
    if failures:
        print(f"FAILED {failures}/{len(selected)} cases", file=sys.stderr)
        return 1
    print(f"PASSED {len(selected)}/{len(selected)} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
