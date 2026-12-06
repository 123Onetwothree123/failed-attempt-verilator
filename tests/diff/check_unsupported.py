#!/usr/bin/env python3
"""Require G1 to reject every construct outside the supported subset."""

import argparse
import json
import os
import subprocess
import sys

import run_diff

REPO = run_diff.REPO
SV_DIR = os.path.join(REPO, "tests", "unsupported")
BUILD_DIR = os.path.join(REPO, "build", "unsupported")
DEFAULT_EXTRACTOR = "/home/abc/gsim-sv-proto-g1/ir/extract.py"

CASES = {
    "async_reset": "async-reset",
    "dynamic_lvalue": "dynamic-lvalue",
    "latch": "latch",
    "negedge": "negedge-clock",
    "timing": "timing",
}


def extract(extractor: str, case: str) -> tuple[dict | None, str]:
    sv_path = os.path.join(SV_DIR, case + ".sv")
    work = os.path.join(BUILD_DIR, case)
    os.makedirs(work, exist_ok=True)
    ir_path = os.path.join(work, "case.ir.json")
    obj_dir = os.path.join(work, "obj")
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", "/home/abc/verilator")
    result = run_diff.run_locked(
        [sys.executable, extractor, "--verilator-json", "--top", "top",
         "--out", ir_path, "--outdir", obj_dir, sv_path],
        cwd=work,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()
        return None, tail[-1] if tail else "extractor failed"
    if not os.path.isfile(ir_path):
        return None, "extractor wrote no IR"
    with open(ir_path, "r", encoding="utf-8") as handle:
        return json.load(handle), ""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extractor",
                        default=os.environ.get("G4_G1_EXTRACTOR",
                                               DEFAULT_EXTRACTOR))
    parser.add_argument("--case", action="append", default=[])
    args = parser.parse_args(argv[1:])
    selected = args.case or sorted(CASES)
    try:
        run_diff.check_memory()
    except run_diff.HarnessError as error:
        print(f"STOP {error}", file=sys.stderr)
        return 2

    failures = 0
    for case in selected:
        if case not in CASES:
            print(f"unknown case {case}", file=sys.stderr)
            return 2
        document, error = extract(args.extractor, case)
        if document is None:
            print(f"FAIL case={case} expected={CASES[case]} error={error}")
            failures += 1
            continue
        reasons = [
            op.get("reason", "") for op in document.get("ops", [])
            if op.get("op") == "unsupported"
        ]
        if any(CASES[case] in reason for reason in reasons):
            print(f"PASS case={case} reason={CASES[case]}")
        else:
            actual = "; ".join(reasons) if reasons else "<none>"
            print(f"FAIL case={case} expected={CASES[case]} actual={actual}")
            failures += 1
    if failures:
        print(f"FAILED {failures}/{len(selected)} unsupported cases",
              file=sys.stderr)
        return 1
    print(f"PASSED {len(selected)}/{len(selected)} unsupported cases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
