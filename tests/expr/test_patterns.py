#!/usr/bin/env python3
"""Focused differential cases for every rewrite in gen/opt/patterns.py."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from expr_common import (IRBuilder, check_differential, exhaustive_actions,
                         report)

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


@case
def onehot():
    b = IRBuilder()
    s = b.input("s", 3)
    sv = b.varop(s)
    one = b.const(8, 1)
    sh = b.add("shl", 8, [one, sv])
    sl = b.add("slice", 1, [sh], lsb=3)
    out = b.output("out", 1)
    b.drive(out, sl)
    actions = exhaustive_actions([s], [range(8)])
    return check_differential(b.ir(), actions)


@case
def onehot_out_of_range():
    b = IRBuilder()
    s = b.input("s", 2)
    sv = b.varop(s)
    one = b.const(4, 1)
    sh = b.add("shl", 4, [one, sv])
    sl = b.add("slice", 1, [sh], lsb=7)
    out = b.output("out", 1)
    b.drive(out, sl)
    actions = exhaustive_actions([s], [range(4)])
    return check_differential(b.ir(), actions)


@case
def eq_concat():
    b = IRBuilder()
    a = b.input("a", 4)
    c = b.input("c", 3)
    av, cv = b.varop(a), b.varop(c)
    cat = b.add("concat", 7, [av, cv])
    k = b.const(7, 0b1011010)
    eq = b.add("eq", 1, [cat, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([a, c], [range(16), range(8)])
    return check_differential(b.ir(), actions)


@case
def eq_concat_false():
    b = IRBuilder()
    a = b.input("a", 4)
    c = b.input("c", 3)
    av, cv = b.varop(a), b.varop(c)
    cat = b.add("concat", 7, [av, cv])
    k = b.const(9, 0b100000000)
    eq = b.add("eq", 1, [cat, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([a, c], [range(16), range(8)])
    return check_differential(b.ir(), actions)


@case
def eq_or_shl():
    b = IRBuilder()
    a = b.input("a", 3)
    c = b.input("c", 2)
    av, cv = b.varop(a), b.varop(c)
    k2 = b.const(4, 2)
    sh = b.add("shl", 5, [av, k2])
    o = b.add("or", 5, [sh, cv])
    k = b.const(5, 0b10110)
    eq = b.add("eq", 1, [o, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([a, c], [range(8), range(4)])
    return check_differential(b.ir(), actions)


@case
def eq_zext_fits():
    b = IRBuilder()
    x = b.input("x", 4)
    xv = b.varop(x)
    z = b.add("zext", 8, [xv])
    k = b.const(8, 10)
    eq = b.add("eq", 1, [z, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([x], [range(16)])
    return check_differential(b.ir(), actions)


@case
def eq_zext_too_big():
    b = IRBuilder()
    x = b.input("x", 4)
    xv = b.varop(x)
    z = b.add("zext", 8, [xv])
    k = b.const(8, 200)
    eq = b.add("eq", 1, [z, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([x], [range(16)])
    return check_differential(b.ir(), actions)


@case
def eq_slice():
    b = IRBuilder()
    x = b.input("x", 16)
    xv = b.varop(x)
    sl = b.add("slice", 5, [xv], lsb=4)
    k = b.const(5, 13)
    eq = b.add("eq", 1, [sl, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([x], [range(0, 65536, 37)])
    return check_differential(b.ir(), actions)


@case
def shift_slice():
    b = IRBuilder()
    x = b.input("x", 16)
    xv = b.varop(x)
    k = b.const(4, 3)
    shl = b.add("shl", 16, [xv, k])
    shr = b.add("shr", 16, [xv, k])
    sar = b.add("sar", 16, [xv, k])
    s0 = b.add("slice", 8, [shl], lsb=5)
    s1 = b.add("slice", 8, [shr], lsb=2)
    s2 = b.add("slice", 8, [sar], lsb=2)
    m0 = b.add("xor", 8, [s0, s1])
    m1 = b.add("xor", 8, [m0, s2])
    out = b.output("out", 8)
    b.drive(out, m1)
    actions = exhaustive_actions([x], [range(0, 65536, 41)])
    return check_differential(b.ir(), actions)


@case
def mux_same_and_const():
    b = IRBuilder()
    c = b.input("c", 1)
    x = b.input("x", 8)
    y = b.input("y", 8)
    cv, xv, yv = b.varop(c), b.varop(x), b.varop(y)
    one = b.const(1, 1)
    zero = b.const(1, 0)
    m0 = b.add("mux", 8, [cv, xv, xv])
    m1 = b.add("mux", 8, [one, xv, yv])
    m2 = b.add("mux", 8, [zero, xv, yv])
    m3 = b.add("mux", 8, [cv, m1, m2])
    m4 = b.add("mux", 8, [cv, m0, m3])
    out = b.output("out", 8)
    b.drive(out, m4)
    actions = exhaustive_actions([c, x, y],
                                 [range(2), range(0, 256, 29),
                                  range(0, 256, 31)])
    return check_differential(b.ir(), actions)


@case
def mux_nested_same_cond():
    b = IRBuilder()
    c = b.input("c", 1)
    a = b.input("a", 8)
    x = b.input("x", 8)
    y = b.input("y", 8)
    cv, av, xv, yv = b.varop(c), b.varop(a), b.varop(x), b.varop(y)
    inner = b.add("mux", 8, [cv, xv, yv])
    outer = b.add("mux", 8, [cv, inner, av])
    outer2 = b.add("mux", 8, [cv, av, inner])
    m = b.add("xor", 8, [outer, outer2])
    out = b.output("out", 8)
    b.drive(out, m)
    actions = exhaustive_actions([c, a, x, y],
                                 [range(2), range(0, 256, 17),
                                  range(0, 256, 19), range(0, 256, 23)])
    return check_differential(b.ir(), actions)


@case
def mux_factoring():
    b = IRBuilder()
    c1 = b.input("c1", 1)
    c2 = b.input("c2", 1)
    a = b.input("a", 8)
    x = b.input("x", 8)
    y = b.input("y", 8)
    z = b.input("z", 8)
    v = [b.varop(i) for i in (c1, c2, a, x, y, z)]
    i1 = b.add("mux", 8, [v[1], v[3], v[4]])
    i2 = b.add("mux", 8, [v[1], v[5], v[2]])
    outer = b.add("mux", 8, [v[0], i1, i2])
    out = b.output("out", 8)
    b.drive(out, outer)
    actions = exhaustive_actions(
        [c1, c2, a, x, y, z],
        [range(2), range(2), range(0, 256, 13), range(0, 256, 11),
         range(0, 256, 7), range(0, 256, 5)])
    return check_differential(b.ir(), actions)


@case
def concat_adjacent_slices():
    b = IRBuilder()
    x = b.input("x", 16)
    xv = b.varop(x)
    lo = b.add("slice", 4, [xv], lsb=0)
    hi = b.add("slice", 4, [xv], lsb=4)
    cat = b.add("concat", 8, [hi, lo])
    out = b.output("out", 8)
    b.drive(out, cat)
    actions = exhaustive_actions([x], [range(0, 65536, 53)])
    return check_differential(b.ir(), actions)


@case
def slice_concat():
    b = IRBuilder()
    a = b.input("a", 4)
    c = b.input("c", 3)
    av, cv = b.varop(a), b.varop(c)
    cat = b.add("concat", 7, [av, cv])
    sl = b.add("slice", 2, [cat], lsb=1)
    out = b.output("out", 2)
    b.drive(out, sl)
    actions = exhaustive_actions([a, c], [range(16), range(8)])
    return check_differential(b.ir(), actions)


@case
def full_slice():
    b = IRBuilder()
    x = b.input("x", 12)
    xv = b.varop(x)
    sl = b.add("slice", 12, [xv], lsb=0)
    out = b.output("out", 12)
    b.drive(out, sl)
    actions = exhaustive_actions([x], [range(0, 4096, 61)])
    return check_differential(b.ir(), actions)


@case
def eq_concat_mixed_const():
    b = IRBuilder()
    a = b.input("a", 4)
    c = b.input("c", 3)
    av, cv = b.varop(a), b.varop(c)
    k0 = b.const(2, 0b10)
    cat = b.add("concat", 9, [av, k0, cv])
    k = b.const(9, 0b1011_10_011)
    eq = b.add("eq", 1, [cat, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([a, c], [range(16), range(8)])
    return check_differential(b.ir(), actions)


@case
def slice_concat_spanning():
    b = IRBuilder()
    a = b.input("a", 4)
    c = b.input("c", 3)
    av, cv = b.varop(a), b.varop(c)
    cat = b.add("concat", 7, [av, cv])
    sl = b.add("slice", 4, [cat], lsb=2)
    out = b.output("out", 4)
    b.drive(out, sl)
    actions = exhaustive_actions([a, c], [range(16), range(8)])
    return check_differential(b.ir(), actions)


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
