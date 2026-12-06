#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026-2026 Wilson Snyder
# SPDX-License-Identifier: LGPL-3.0-only OR Artistic-2.0

"""M1 synthetic differential suite for the GSIM-style backend.

For every fixture under ``tests/fixtures`` the suite runs the off
(``--max-supernode 1``) and on (default 35) partitions against the reference
interpreter. It also runs the dormant-branch case with a long input hold and
checks that an ``unsupported`` op aborts the generated model at construction.
"""

import glob
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "gen"))

from gen import codegen, run_synth


def compile_model(ir_path, out_dir, extra=None, profile=False):
    from gen import ir as ir_mod
    ir = ir_mod.load_ir(ir_path)
    codegen.generate(ir, out_dir, cap=35, profile=profile)
    binary = os.path.join(out_dir, "synth")
    cmd = [os.environ.get("CXX", "g++"), "-O3", "-std=c++17",
           "-I", out_dir, os.path.join(out_dir, "model.cpp"),
           os.path.join(ROOT, "gen", "synth_main.cpp"), "-o", binary]
    cmd.extend(extra or [])
    subprocess.run(cmd, check=True)
    return binary


def check_unsupported():
    cases = [("tests/unsupported.ir.json", "test construct"),
             ("tests/unsupported_ref.ir.json", "boom ref")]
    ok = True
    for rel, needle in cases:
        ir_path = os.path.join(ROOT, rel)
        work = tempfile.mkdtemp(prefix="gsim-unsup-", dir="/tmp/opencode")
        try:
            binary = compile_model(ir_path, work)
        except subprocess.CalledProcessError:
            print("FAIL unsupported: generation/compile failed for %s" % rel)
            ok = False
            continue
        plan = os.path.join(work, "empty.plan")
        open(plan, "w").close()
        proc = subprocess.run([binary, plan], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True,
                              encoding="latin-1")
        good = proc.returncode != 0 and needle in proc.stderr
        if not good:
            print("FAIL unsupported: %s rc=%d stderr=%r"
                  % (rel, proc.returncode, proc.stderr))
            ok = False
        else:
            print("PASS unsupported aborts at construction: %s" % rel)
    return ok


def main():
    fixtures = sorted(glob.glob(os.path.join(ROOT, "tests", "fixtures", "*.ir.json")))
    failures = 0
    for path in fixtures:
        for cap in (1, 35):
            ok, _ = run_synth.run(path, cap, 40, 1)
            if not ok:
                failures += 1
    dormant = os.path.join(ROOT, "tests", "fixtures", "dormant.ir.json")
    for cap in (1, 8, 35):
        ok, _ = run_synth.run(dormant, cap, 80, 1, hold=20, profile=True)
        if not ok:
            failures += 1
    if not check_unsupported():
        failures += 1
    print("RESULT %s failures=%d fixtures=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, len(fixtures)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
