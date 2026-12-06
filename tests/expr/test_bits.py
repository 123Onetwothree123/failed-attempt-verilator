#!/usr/bin/env python3
"""Focused differential cases for gen/opt/bits.py wide narrowing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from expr_common import (IRBuilder, check_differential, make_plan, optimize,
                         report)
from gen import ir as ir_mod

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def _plan(raw, cycles=6, seed=7):
    return make_plan(ir_mod.IR(raw), cycles, seed)


def _widths(d, name):
    return [o["width"] for o in d["ops"] if o["op"] == name]


def _max_width(d, skip=("var",)):
    return max((o["width"] for o in d["ops"] if o["op"] not in skip),
               default=0)


@case
def wide65_add_low_slice():
    b = IRBuilder()
    x = b.input("x", 65)
    xv = b.varop(x)
    k = b.const(65, (1 << 64) | 12345)
    add = b.add("add", 65, [xv, k])
    sl = b.add("slice", 32, [add], lsb=0)
    out = b.output("out", 32)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "add") and max(_widths(d, "add")) > 64:
        ok, detail = False, "65-bit add was not narrowed: %s" % _widths(d, "add")
    return ok, detail


@case
def wide71_mux_low_slice():
    b = IRBuilder()
    x = b.input("x", 71)
    y = b.input("y", 71)
    c = b.input("c", 1)
    xv, yv, cv = b.varop(x), b.varop(y), b.varop(c)
    m = b.add("mux", 71, [cv, xv, yv])
    sl = b.add("slice", 40, [m], lsb=0)
    out = b.output("out", 40)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "mux") and max(_widths(d, "mux")) > 64:
        ok, detail = False, "71-bit mux was not narrowed: %s" % _widths(d, "mux")
    return ok, detail


@case
def wide129_add_low64():
    b = IRBuilder()
    x = b.input("x", 129)
    xv = b.varop(x)
    k = b.const(129, (1 << 128) | 99)
    add = b.add("add", 129, [xv, k])
    sl = b.add("slice", 64, [add], lsb=0)
    out = b.output("out", 64)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "add") and max(_widths(d, "add")) > 64:
        ok, detail = False, "129-bit add was not narrowed: %s" % _widths(d, "add")
    return ok, detail


@case
def wide1017_mux_low70():
    b = IRBuilder()
    x = b.input("x", 1017)
    y = b.input("y", 1017)
    c = b.input("c", 1)
    xv, yv, cv = b.varop(x), b.varop(y), b.varop(c)
    m = b.add("mux", 1017, [cv, xv, yv])
    sl = b.add("slice", 70, [m], lsb=0)
    out = b.output("out", 70)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "mux") and max(_widths(d, "mux")) > 128:
        ok, detail = False, ("1017-bit mux was not narrowed: %s"
                             % _widths(d, "mux"))
    return ok, detail


@case
def wide65_full_used():
    b = IRBuilder()
    x = b.input("x", 65)
    y = b.input("y", 65)
    xv, yv = b.varop(x), b.varop(y)
    add = b.add("add", 65, [xv, yv])
    out = b.output("out", 65)
    b.drive(out, add)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and max(_widths(d, "add")) != 65:
        ok, detail = False, "fully used 65-bit add changed width"
    return ok, detail


@case
def concat_trimmed():
    b = IRBuilder()
    x = b.input("x", 33)
    y = b.input("y", 32)
    xv, yv = b.varop(x), b.varop(y)
    cat = b.add("concat", 65, [xv, yv])
    z = b.add("zext", 70, [cat])
    sl = b.add("slice", 32, [z], lsb=0)
    out = b.output("out", 32)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "concat") and max(_widths(d, "concat")) > 32:
        ok, detail = False, ("65-bit concat was not trimmed: %s"
                             % _widths(d, "concat"))
    return ok, detail


@case
def wide_zext_narrowed():
    b = IRBuilder()
    x = b.input("x", 32)
    xv = b.varop(x)
    z = b.add("zext", 129, [xv])
    sl = b.add("slice", 40, [z], lsb=0)
    out = b.output("out", 40)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "zext") and max(_widths(d, "zext")) > 64:
        ok, detail = False, ("129-bit zext was not narrowed: %s"
                             % _widths(d, "zext"))
    return ok, detail


@case
def wide71_full_used():
    b = IRBuilder()
    x = b.input("x", 71)
    y = b.input("y", 71)
    xv, yv = b.varop(x), b.varop(y)
    add = b.add("add", 71, [xv, yv])
    out = b.output("out", 71)
    b.drive(out, add)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and max(_widths(d, "add")) != 71:
        ok, detail = False, "fully used 71-bit add changed width"
    return ok, detail


@case
def wide_sext_low_slice():
    b = IRBuilder()
    x = b.input("x", 32)
    xv = b.varop(x)
    s = b.add("sext", 65, [xv], signed=True)
    sl = b.add("slice", 8, [s], lsb=0)
    out = b.output("out", 8)
    b.drive(out, sl)
    raw = b.ir()
    ok, detail = check_differential(raw, _plan(raw))
    d = optimize(raw)
    if ok and _widths(d, "sext") and max(_widths(d, "sext")) > 64:
        ok, detail = False, ("65-bit sext was not narrowed: %s"
                             % _widths(d, "sext"))
    return ok, detail


@case
def wide_sext_sign_region():
    b = IRBuilder()
    x = b.input("x", 32)
    xv = b.varop(x)
    s = b.add("sext", 65, [xv], signed=True)
    sl = b.add("slice", 8, [s], lsb=40)
    out = b.output("out", 8)
    b.drive(out, sl)
    raw = b.ir()
    return check_differential(raw, _plan(raw))


def main():
    failures = 0
    for fn in CASES:
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        if not report(fn.__name__, ok, detail):
            failures += 1
    print("RESULT %s failures=%d cases=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, len(CASES)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
