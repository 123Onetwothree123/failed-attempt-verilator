#!/usr/bin/env python3
"""Compare two GSIM MT count traces (maskor vs branch)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trace_active import read_trace  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, required=True)
    args = ap.parse_args(argv)
    a = read_trace(args.a)
    b = read_trace(args.b)
    if a.n_groups != b.n_groups or a.n_words != b.n_words:
        print("header mismatch", a.n_groups, b.n_groups, a.n_words, b.n_words)
        return 1
    ok = True
    for name in ("cycles", "phase", "n_edges", "n_eval", "n_left", "ops_eval"):
        x = getattr(a, name)
        y = getattr(b, name)
        same = x.shape == y.shape and bool((x == y).all())
        print(f"{name}: {'identical' if same else 'DIFF'}")
        ok = ok and same
    for name in ("eval_count", "pair_count"):
        x = getattr(a, name)
        y = getattr(b, name)
        same = x.shape == y.shape and bool((x == y).all())
        print(f"{name}: {'identical' if same else 'DIFF'} "
              f"(a sum {int(x.sum())}, b sum {int(y.sum())})")
        ok = ok and same
    print("RESULT", "PASS" if ok else "FAIL")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
