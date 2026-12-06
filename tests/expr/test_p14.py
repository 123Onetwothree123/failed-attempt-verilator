#!/usr/bin/env python3
"""Differential cases for the P14 casefold and extfold passes."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from expr_common import (IRBuilder, check_differential, exhaustive_actions,
                         optimize, report)

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def check_fold(raw, actions, passes, want_fewer=True):
    ok, detail = check_differential(raw, actions, passes=passes)
    if not ok:
        return ok, detail
    opt = optimize(raw, passes)
    if want_fewer and len(opt["ops"]) >= len(raw["ops"]):
        return False, "no reduction: %d -> %d" % (len(raw["ops"]),
                                                  len(opt["ops"]))
    if not want_fewer and len(opt["ops"]) != len(raw["ops"]):
        return False, "unexpected rewrite: %d -> %d" % (len(raw["ops"]),
                                                        len(opt["ops"]))
    return True, ""


@case
def case_identity():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    vals = [b.const(2, i) for i in range(4)]
    eq0 = b.add("eq", 1, [xv, vals[0]])
    eq1 = b.add("eq", 1, [xv, vals[1]])
    eq2 = b.add("eq", 1, [xv, vals[2]])
    m0 = b.add("mux", 2, [eq2, vals[2], vals[3]])
    m1 = b.add("mux", 2, [eq1, vals[1], m0])
    m2 = b.add("mux", 2, [eq0, vals[0], m1])
    out = b.output("out", 2)
    b.drive(out, m2)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",))


@case
def case_identity_top_driver():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    vals = [b.const(2, i) for i in range(4)]
    eq0 = b.add("eq", 1, [xv, vals[0]])
    eq1 = b.add("eq", 1, [xv, vals[1]])
    m0 = b.add("mux", 2, [eq1, vals[1], vals[2]])
    m1 = b.add("mux", 2, [eq0, vals[0], m0])
    out = b.output("out", 2)
    b.drive(out, m1)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_identity_width_mismatch_kept():
    b = IRBuilder()
    x = b.input("x", 2)
    y = b.input("y", 2)
    xv, yv = b.varop(x), b.varop(y)
    vals = [b.const(4, i) for i in range(4)]
    eq0 = b.add("eq", 1, [xv, b.const(2, 0)])
    eq1 = b.add("eq", 1, [xv, b.const(2, 1)])
    eq2 = b.add("eq", 1, [xv, b.const(2, 2)])
    m0 = b.add("mux", 4, [eq2, vals[2], vals[3]])
    m1 = b.add("mux", 4, [eq1, vals[1], m0])
    m2 = b.add("mux", 4, [eq0, vals[0], m1])
    cat = b.add("concat", 6, [m2, yv])
    out = b.output("out", 6)
    b.drive(out, cat)
    actions = exhaustive_actions([x, y], [range(4), range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_partial_not_identity():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    c0 = b.const(2, 0)
    c1 = b.const(2, 1)
    c5 = b.const(2, 5)
    eq0 = b.add("eq", 1, [xv, c0])
    eq1 = b.add("eq", 1, [xv, c1])
    m0 = b.add("mux", 2, [eq1, c1, c5])
    m1 = b.add("mux", 2, [eq0, c0, m0])
    out = b.output("out", 2)
    b.drive(out, m1)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_nonconst_not_identity():
    b = IRBuilder()
    x = b.input("x", 2)
    a = b.input("a", 2)
    xv, av = b.varop(x), b.varop(a)
    c0 = b.const(2, 0)
    c1 = b.const(2, 1)
    eq0 = b.add("eq", 1, [xv, c0])
    eq1 = b.add("eq", 1, [xv, c1])
    m0 = b.add("mux", 2, [eq1, c1, av])
    m1 = b.add("mux", 2, [eq0, c0, m0])
    out = b.output("out", 2)
    b.drive(out, m1)
    actions = exhaustive_actions([x, a], [range(4), range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_small_true():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    c0 = b.const(2, 0)
    one = b.const(1, 1)
    zero = b.const(1, 0)
    eq0 = b.add("eq", 1, [xv, c0])
    m = b.add("mux", 1, [eq0, one, zero])
    out = b.output("out", 1)
    b.drive(out, m)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_small_false():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    c0 = b.const(2, 0)
    one = b.const(1, 1)
    zero = b.const(1, 0)
    eq0 = b.add("eq", 1, [xv, c0])
    m = b.add("mux", 1, [eq0, zero, one])
    out = b.output("out", 1)
    b.drive(out, m)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def case_small_internal():
    b = IRBuilder()
    x = b.input("x", 2)
    y = b.input("y", 1)
    xv, yv = b.varop(x), b.varop(y)
    c0 = b.const(2, 0)
    one = b.const(1, 1)
    zero = b.const(1, 0)
    eq0 = b.add("eq", 1, [xv, c0])
    m = b.add("mux", 1, [eq0, one, zero])
    a = b.add("and", 1, [m, yv])
    out = b.output("out", 1)
    b.drive(out, a)
    actions = exhaustive_actions([x, y], [range(4), range(2)])
    return check_fold(b.ir(), actions, ("casefold",))


@case
def case_shared_eq_other_use():
    b = IRBuilder()
    x = b.input("x", 2)
    xv = b.varop(x)
    vals = [b.const(2, i) for i in range(4)]
    eq0 = b.add("eq", 1, [xv, vals[0]])
    eq1 = b.add("eq", 1, [xv, vals[1]])
    m0 = b.add("mux", 2, [eq1, vals[1], vals[2]])
    m1 = b.add("mux", 2, [eq0, vals[0], m0])
    other = b.add("or", 1, [eq0, eq1])
    out = b.output("out", 2)
    b.drive(out, m1)
    out2 = b.output("out2", 1)
    b.drive(out2, other)
    actions = exhaustive_actions([x], [range(4)])
    return check_fold(b.ir(), actions, ("casefold",), want_fewer=False)


@case
def zext_into_add():
    b = IRBuilder()
    x = b.input("x", 4)
    y = b.input("y", 4)
    xv, yv = b.varop(x), b.varop(y)
    z = b.add("zext", 8, [xv])
    s = b.add("add", 8, [z, yv])
    out = b.output("out", 8)
    b.drive(out, s)
    actions = exhaustive_actions([x, y], [range(16), range(16)])
    return check_fold(b.ir(), actions, ("extfold",))


@case
def zext_into_mux_and_eq():
    b = IRBuilder()
    x = b.input("x", 4)
    y = b.input("y", 4)
    xv, yv = b.varop(x), b.varop(y)
    z = b.add("zext", 8, [xv])
    m = b.add("mux", 8, [yv, z, yv])
    k = b.const(8, 9)
    eq = b.add("eq", 1, [m, k])
    out = b.output("out", 1)
    b.drive(out, eq)
    actions = exhaustive_actions([x, y], [range(16), range(16)])
    return check_fold(b.ir(), actions, ("extfold",))


@case
def zext_into_concat_kept():
    b = IRBuilder()
    x = b.input("x", 4)
    xv = b.varop(x)
    z = b.add("zext", 8, [xv])
    cat = b.add("concat", 12, [z, xv])
    out = b.output("out", 12)
    b.drive(out, cat)
    actions = exhaustive_actions([x], [range(16)])
    return check_fold(b.ir(), actions, ("extfold",), want_fewer=False)


@case
def zext_shift_value_kept():
    b = IRBuilder()
    x = b.input("x", 4)
    n = b.input("n", 2)
    xv, nv = b.varop(x), b.varop(n)
    z = b.add("zext", 8, [xv])
    sh = b.add("shl", 8, [z, nv])
    out = b.output("out", 8)
    b.drive(out, sh)
    actions = exhaustive_actions([x, n], [range(16), range(4)])
    return check_fold(b.ir(), actions, ("extfold",), want_fewer=False)


@case
def zext_shift_amount():
    b = IRBuilder()
    x = b.input("x", 8)
    n = b.input("n", 2)
    xv, nv = b.varop(x), b.varop(n)
    z = b.add("zext", 8, [nv])
    sh = b.add("shr", 8, [xv, z])
    out = b.output("out", 8)
    b.drive(out, sh)
    actions = exhaustive_actions([x, n], [range(256), range(4)])
    return check_fold(b.ir(), actions, ("extfold",))


@case
def zext_signed_compare_kept():
    b = IRBuilder()
    x = b.input("x", 4)
    y = b.input("y", 4)
    xv, yv = b.varop(x), b.varop(y)
    z = b.add("zext", 8, [xv])
    lt = b.add("lt", 1, [z, yv], signed=True)
    out = b.output("out", 1)
    b.drive(out, lt)
    actions = exhaustive_actions([x, y], [range(16), range(16)])
    return check_fold(b.ir(), actions, ("extfold",), want_fewer=False)


@case
def zext_redand_kept():
    b = IRBuilder()
    x = b.input("x", 3)
    xv = b.varop(x)
    z = b.add("zext", 5, [xv])
    r = b.add("redand", 1, [z])
    out = b.output("out", 1)
    b.drive(out, r)
    actions = exhaustive_actions([x], [range(8)])
    return check_fold(b.ir(), actions, ("extfold",), want_fewer=False)


@case
def zext_top_output_protected():
    b = IRBuilder()
    x = b.input("x", 4)
    xv = b.varop(x)
    z = b.add("zext", 8, [xv])
    out = b.output("out", 8)
    b.drive(out, z)
    actions = exhaustive_actions([x], [range(16)])
    return check_fold(b.ir(), actions, ("extfold",), want_fewer=False)


@case
def zext_slice_within_source():
    b = IRBuilder()
    x = b.input("x", 16)
    xv = b.varop(x)
    z = b.add("zext", 32, [xv])
    sl = b.add("slice", 8, [z], lsb=4)
    out = b.output("out", 8)
    b.drive(out, sl)
    actions = exhaustive_actions([x], [range(0, 65536, 59)])
    return check_fold(b.ir(), actions, ("extfold",))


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
