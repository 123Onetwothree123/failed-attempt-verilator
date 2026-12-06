#!/usr/bin/env python3
"""Differential tests for the Stage 1 IR optimizer.

Every fixture is optimized and traced through gen.interp before/after,
comparing top outputs, side effects, register state and memory contents.
The NPC IR runs a short synthetic trace (2 reset steps + 20 input changes)
with the same comparison.
"""

import argparse
import copy
import glob
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from gen import interp, ir as ir_mod, run_synth  # noqa: E402
from gen.opt import pipeline, util  # noqa: E402

PASSES = ["fold", "simplify", "cse", "alias", "dce"]


def optimize(raw):
    d = copy.deepcopy(raw)
    pipeline.run(d, PASSES)
    return d


def trace(ir, actions):
    it = interp.Interp(ir)
    out_buf = StringIO()
    err_buf = StringIO()
    lines = []
    ids = {v.name: v.id for v in ir.vars}
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        for kind, name, value in actions:
            if kind == "set":
                it.set_input(ids[name], value)
            elif kind == "step":
                it.step()
            else:
                parts = ["cycle %d" % it.cycle]
                for vid in ir.outputs:
                    var = ir.var(vid)
                    parts.append("%s=%s" % (
                        var.name,
                        run_synth._trace_value(it.read_output(vid),
                                               var.width)))
                parts.append("finished=%d" % (1 if it.finished else 0))
                lines.append(" ".join(parts))
    regs = {ir.var(k).name: v for k, v in it.regs.items()}
    mems = {ir.var(k).name: v for k, v in it.mems.items()}
    return lines, out_buf.getvalue(), err_buf.getvalue(), regs, mems


def actions_for(ir, cycles, seed, hold):
    actions = []
    for kind, v, value in run_synth._plan(ir, cycles, seed, hold):
        actions.append((kind, v.name if v is not None else None, value))
    return actions


def compare(tag, orig, opt):
    ir_a = ir_mod.IR(orig)
    ir_b = ir_mod.IR(opt)
    ok = True
    for cycles, seed, hold in ((40, 1, 0), (40, 2, 5)):
        actions = actions_for(ir_a, cycles, seed, hold)
        ta = trace(ir_a, actions)
        tb = trace(ir_b, actions)
        names = ("trace", "stdout", "stderr", "regs", "mems")
        for name, a, b in zip(names, ta, tb):
            if a != b:
                ok = False
                print("FAIL %s %s seed=%d" % (tag, name, seed))
                if name == "trace":
                    for i in range(max(len(a), len(b))):
                        x = a[i] if i < len(a) else "<missing>"
                        y = b[i] if i < len(b) else "<missing>"
                        if x != y:
                            print("  line %d\n   orig: %s\n   opt : %s"
                                  % (i, x, y))
                            break
                break
    print("%s %s ops=%d->%d vars=%d->%d"
          % ("PASS" if ok else "FAIL", tag, len(orig["ops"]), len(opt["ops"]),
             len(orig["vars"]), len(opt["vars"])))
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--npc", default=os.path.join(ROOT, "out",
                                                 "stage0.ir.json"))
    ap.add_argument("--npc-cycles", type=int, default=22)
    ap.add_argument("--skip-npc", action="store_true")
    ap.add_argument("--fixtures", action="append", default=None)
    a = ap.parse_args(argv)
    failures = 0
    dirs = a.fixtures or [os.path.join(ROOT, "tests", "fixtures"),
                          os.path.join(ROOT, "tests", "opt", "fixtures")]
    fixtures = []
    for fx in dirs:
        fixtures.extend(sorted(glob.glob(os.path.join(fx, "*.ir.json"))))
    for path in fixtures:
        raw = util.load(path)
        opt = optimize(raw)
        util.validate(opt)
        if not compare(os.path.basename(path), raw, opt):
            failures += 1
    if not a.skip_npc and os.path.exists(a.npc):
        raw = util.load(a.npc)
        opt = optimize(raw)
        util.validate(opt)
        if not compare(os.path.basename(a.npc), raw, opt):
            failures += 1
    print("RESULT %s failures=%d fixtures=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, len(fixtures)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
