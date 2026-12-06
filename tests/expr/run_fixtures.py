#!/usr/bin/env python3
"""Differential fixture runner for the N2 expression passes.

Applies ``patterns,bits`` to every ``tests/fixtures/*.ir.json`` and compares a
deterministic ``gen.interp`` trace of the original and optimized IR (outputs,
side effects, registers, memories).  With ``--npc`` it also runs a short
synthetic trace on ``out/stage0.ir.json``.
"""

import argparse
import glob
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from expr_common import (check_differential, make_plan, optimize, report,
                         ROOT)  # noqa: E402
from gen import ir as ir_mod  # noqa: E402


def run_fixtures(cycles=12, seed=1, codegen=False):
    failures = 0
    paths = sorted(glob.glob(os.path.join(
        ROOT, "tests", "fixtures", "*.ir.json")))
    for path in paths:
        with open(path) as f:
            raw = json.load(f)
        actions = make_plan(ir_mod.IR(raw), cycles, seed)
        try:
            ok, detail = check_differential(raw, actions)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        name = "fixture:" + os.path.basename(path)
        if not report(name, ok, detail):
            failures += 1
            continue
        if codegen:
            try:
                from gen import run_synth
                opt = optimize(raw)
                fd, tmp = tempfile.mkstemp(suffix=".ir.json",
                                          dir="/tmp/opencode")
                with os.fdopen(fd, "w") as f:
                    json.dump(opt, f)
                cok, _ = run_synth.run(tmp, 35, 20, seed)
                os.unlink(tmp)
            except Exception as exc:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                cok = False
                detail = "%s: %s" % (type(exc).__name__, exc)
            if not report("codegen:" + os.path.basename(path), cok, detail):
                failures += 1
    return failures, len(paths)


def run_npc(path, cycles=3, seed=1):
    with open(path) as f:
        raw = json.load(f)
    actions = make_plan(ir_mod.IR(raw), cycles, seed)
    try:
        ok, detail = check_differential(raw, actions)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
    name = "npc-short-trace:" + os.path.basename(path)
    report(name, ok, detail)
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--npc")
    ap.add_argument("--codegen", action="store_true")
    a = ap.parse_args(argv)
    failures, total = run_fixtures(a.cycles, a.seed, a.codegen)
    if a.npc:
        failures += run_npc(a.npc, 3, a.seed)
        total += 1
    print("RESULT %s failures=%d fixtures=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, total))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
