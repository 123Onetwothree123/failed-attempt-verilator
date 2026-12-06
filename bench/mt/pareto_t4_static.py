#!/usr/bin/env python3
"""Static T=4 contiguous-partition Pareto with the M2-calibrated cross cost.

Cross cost: 3.029 ms per cross field over the full image (calibrated on M2's
T=2 K=64 10.871 s / 2,810 fields). The base is the static active-work model
plus 2.5 x 222 ns barrier and 38 ns serial per cycle.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dag import field_info, load_model  # noqa: E402
from sim_partition import read_trace, runs_owner  # noqa: E402

OP = 0.1181
BARRIER = 222.0
SERIAL = 38.0
V = 1.514230e6
K_FIELD = 3.0292092803266075e-3
T1 = 3.902


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--dag", type=Path, required=True)
    ap.add_argument("--trace", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    _obj, eir, _g, model = load_model(args.eir, args.groups, 192)
    fo = field_info(eir, model, None, None)[6]
    flds = [(w, min(rs), max(rs)) for w, rs, _c in fo.values() if rs]
    dag = json.loads(args.dag.read_text())
    ops = np.asarray(dag["ops"], dtype=np.int64)
    tr = read_trace(args.trace)
    ev = tr.eval_count.astype(np.float64)
    n = len(ops)
    active = ev * ops / tr.cycles.size

    def metrics(owner):
        cf = 0
        for w, lo, hi in flds:
            ow = owner[w]
            if ow != owner[lo] or ow != owner[hi]:
                cf += 1
        so = np.array([active[owner == q].sum() for q in range(4)])
        imb = float(so.max() / (so.sum() / 4))
        base = (max(so) * OP + 2.5 * BARRIER + SERIAL) * V / 1e9
        return cf, imb, so, base

    rows = []
    for a, b, c in itertools.combinations(range(8, 788, 16), 3):
        owner = np.zeros(n, dtype=np.int32)
        owner[a:b] = 1
        owner[b:c] = 2
        owner[c:] = 3
        cf, imb, so, base = metrics(owner)
        rows.append({"fields": cf, "imb": imb, "cuts": [a, b, c],
                     "so": [round(float(x), 1) for x in so],
                     "base": base, "wall": base + K_FIELD * cf})
    for k in (16, 32, 48, 64, 96):
        owner = runs_owner(n, 4, k)
        cf, imb, so, base = metrics(owner)
        rows.append({"fields": cf, "imb": imb, "cuts": [-k],
                     "so": [round(float(x), 1) for x in so],
                     "base": base, "wall": base + K_FIELD * cf})
    lt = [r for r in rows if r["imb"] < 1.5]
    lo = [r for r in rows if r["fields"] < 500]
    doc = {
        "candidates": len(rows),
        "balance_lt15": len(lt),
        "cross_lt500": len(lo),
        "min_cross_balance_lt15": min(lt, key=lambda r: r["fields"])
        if lt else None,
        "min_balance_cross_lt500": min(lo, key=lambda r: r["imb"])
        if lo else None,
        "k": [r for r in rows if r["cuts"][0] <= 0],
        "top_wall": sorted(rows, key=lambda r: r["wall"])[:20],
        "all": rows,
    }
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in doc.items() if k != "top_wall"},
                     indent=1))
    for r in doc["top_wall"][:8]:
        print(r["fields"], round(r["imb"], 2), r["cuts"],
              round(r["wall"], 2), round(T1 / r["wall"], 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
