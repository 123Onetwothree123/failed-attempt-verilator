#!/usr/bin/env python3
"""Shared helpers for the N2 expression-pass tests.

Every check optimizes a copy of the IR with ``patterns,bits`` and compares a
deterministic ``gen.interp`` trace of the original and the optimized IR: top
outputs after every step, side-effect text, register state and memory
contents.  Nothing here depends on op ids, so the pipeline is free to rebuild
and renumber.
"""

import copy
import hashlib
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gen import interp, ir as ir_mod  # noqa: E402
from gen.opt import pipeline  # noqa: E402

PASSES = ("patterns", "bits")


def value_for(seed, name, epoch, width):
    lanes = max(1, (width + 63) // 64)
    value = 0
    for i in range(lanes):
        h = hashlib.sha256(("%d:%s:%d:%d" % (seed, name, epoch, i)).encode())
        value |= int.from_bytes(h.digest()[:8], "little") << (64 * i)
    if width >= 1:
        value &= (1 << width) - 1
    return value


def input_vars(ir):
    return [v for v in ir.vars if v.kind == "input"]


def make_plan(ir, cycles, seed=1, hold=0):
    actions = []
    names = ir.clock, ir.reset
    for cycle in range(cycles):
        for index, v in enumerate(input_vars(ir)):
            if v.name == names[0]:
                val = cycle & 1
            elif v.name == names[1]:
                val = 1 if cycle < 2 else 0
            else:
                period = hold if hold > 0 else (3 + index % 3)
                val = value_for(seed, v.name, cycle // period, v.width)
            actions.append(("set", v.id, val))
        actions.append(("step",))
    return actions


def run_trace(ir, actions):
    it = interp.Interp(ir)
    out_buf = StringIO()
    err_buf = StringIO()
    lines = []
    by_id = {v.id: v for v in ir.vars}
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        for act in actions:
            if act[0] == "set":
                it.set_input(act[1], act[2])
                continue
            it.step()
            parts = []
            for vid in ir.outputs:
                v = by_id[vid]
                parts.append((v.name, it.read_output(vid)))
            lines.append(tuple(parts))
    return it, lines, out_buf.getvalue(), err_buf.getvalue()


def _mems_equal(m0, m1):
    if set(m0) != set(m1):
        return False
    for key in m0:
        if m0[key] != m1[key]:
            return False
    return True


def optimize(raw, passes=PASSES):
    d = copy.deepcopy(raw)
    pipeline.run(d, list(passes))
    return d


def check_differential(raw, actions, passes=PASSES):
    opt = optimize(raw, passes)
    ir0 = ir_mod.IR(copy.deepcopy(raw))
    ir1 = ir_mod.IR(opt)
    it0, l0, o0, e0 = run_trace(ir0, actions)
    it1, l1, o1, e1 = run_trace(ir1, actions)
    if l0 != l1:
        return False, "output trace differs"
    if o0 != o1:
        return False, "stdout differs: %r vs %r" % (o0, o1)
    if e0 != e1:
        return False, "stderr differs: %r vs %r" % (e0, e1)
    if it0.regs != it1.regs:
        return False, "register state differs"
    if not _mems_equal(it0.mems, it1.mems):
        return False, "memory state differs"
    return True, ""


def make_ir(vars_, ops, outputs, drivers=None, clock="clock",
            reset="reset"):
    return {
        "format": "gsim-sv-ir", "version": 1, "design": "n2test",
        "clock": clock, "reset": reset, "reset_active_high": True,
        "vars": vars_, "ops": ops, "drivers": drivers or [],
        "outputs": outputs, "stats": {},
    }


def var(vid, name, width, kind="wire", top=False, direction=None):
    v = {"id": vid, "name": name, "width": width, "signed": False,
         "kind": kind, "top": top}
    if top:
        v["direction"] = direction or ("input" if kind == "input"
                                       else "output")
    return v


def op(oid, name, width, args, **fields):
    o = {"id": oid, "op": name, "width": width, "signed": False,
         "args": list(args)}
    o.update(fields)
    return o


def report(name, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                      (" -- " + detail) if detail and not ok else ""))
    return ok


class IRBuilder:
    """Small helper for hand-written v1 IRs used by the focused tests."""

    def __init__(self):
        self.vars = []
        self.ops = []
        self.drivers = []

    def input(self, name, width):
        vid = len(self.vars)
        self.vars.append(var(vid, name, width, kind="input", top=True,
                             direction="input"))
        self.vars[-1]["direction"] = "input"
        return vid

    def output(self, name, width):
        vid = len(self.vars)
        self.vars.append(var(vid, name, width, kind="output", top=True,
                             direction="output"))
        self.vars[-1]["direction"] = "output"
        return vid

    def add(self, name, width, args, **fields):
        oid = len(self.ops)
        self.ops.append(op(oid, name, width, args, **fields))
        return oid

    def const(self, width, value):
        return self.add("const", width, [], value=str(value))

    def varop(self, vid):
        return self.add("var", self.vars[vid]["width"], [], var=vid)

    def drive(self, outvid, oid):
        self.ops[oid]["dst"] = outvid
        self.drivers.append({"var": outvid, "op": oid})
        return oid

    def ir(self):
        tops = [v["id"] for v in self.vars if v["top"]]
        return make_ir(self.vars, self.ops, tops, drivers=list(self.drivers))


def exhaustive_actions(inputs, choices):
    """Cartesian product of input values -> set/step actions."""
    import itertools
    actions = []
    for combo in itertools.product(*choices):
        for vid, val in zip(inputs, combo):
            actions.append(("set", vid, val))
        actions.append(("step",))
    return actions

