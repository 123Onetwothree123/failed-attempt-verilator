#!/usr/bin/env python3
"""Focused checks for the gen/opt/cost.py interface N3 imports."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from expr_common import IRBuilder, report
from gen.opt import cost


def _op(name, width=8):
    return {"op": name, "width": width}


def check_materialize():
    ok = True
    ok &= cost.materialize(_op("add"), 1, 0) is False
    ok &= cost.materialize(_op("add"), 2, 0, same_group=False) is True
    ok &= cost.materialize(_op("and"), 2, 0, same_group=True) is False
    ok &= cost.materialize(_op("mul"), 2, 0, same_group=True) is True
    ok &= cost.materialize(_op("add"), 5, 0, same_group=True) is True
    ok &= cost.materialize(_op("var"), 1, 0) is False
    ok &= cost.materialize(_op("mul"), 1, 2) is True
    ok &= cost.materialize(_op("slice"), 0, 0) is False
    ok &= cost.materialize(_op("and"), [1, 2], 0, same_group=True) is False
    ok &= cost.materialize(_op("add"), [1, 2], 0, same_group=False) is True
    return ok, "materialize policy"


def check_expr_cost():
    b = IRBuilder()
    x = b.input("x", 8)
    xv = b.varop(x)
    a = b.add("and", 8, [xv, xv])
    n = b.add("not", 8, [a])
    c = b.add("add", 8, [n, xv])
    raw = b.ir()
    ok = True
    ok &= cost.expr_cost(raw, xv) == 1
    ok &= cost.expr_cost(raw, a) == 3
    ok &= cost.expr_cost(raw, n) == 4
    ok &= cost.expr_cost(raw, c) == 7
    k = b.const(8, 3)
    ok &= cost.expr_cost(b.ir(), k) == 0
    return ok, "expr_cost"


def main():
    failures = 0
    for fn in (check_materialize, check_expr_cost):
        ok, detail = fn()
        if not report(fn.__name__, ok, detail):
            failures += 1
    print("RESULT %s failures=%d cases=2"
          % ("PASS" if failures == 0 else "FAIL", failures))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
