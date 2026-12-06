#!/usr/bin/env python3
"""Bitmap-cost sensitivity for the T=2/T=4 partition Pareto.

Cross cost is expressed as ms per cross field over the full image. The
atomic-inbox calibration is 3.029 ms/field (M2 T=2 K=64, 10.871 s, 2,810
fields). A bitmap that removes the per-cycle RMW is expected to reduce this
by 5-10x, so the table covers 3.029 / 1.5 / 0.6 / 0.3 / 0.1 ms/field.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

T1 = 3.902
KS = (3.029, 1.5, 0.6, 0.3, 0.1)
TARGETS = (("1.15x", T1 / 1.15), ("1.3x", T1 / 1.3),
           ("1.5x", T1 / 1.5), ("G2", 2.17))
OP_NS = 0.1181
V = 1.514230e6
BARRIER1 = 222.0 * V / 1e9


def key_of(r):
    return r.get("name") or "cuts" + str(r["cuts"])


def threshold(rows, target, bkey, fkey):
    pos = [((target - r[bkey]) / r[fkey] * 1000.0, r)
           for r in rows if r[fkey] > 0 and r[bkey] < target]
    return max(pos, key=lambda x: x[0]) if pos else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--t2", type=Path, required=True)
    ap.add_argument("--t4", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    t2 = json.loads(args.t2.read_text())["candidates"]
    t4 = json.loads(args.t4.read_text())["candidates"]
    sets = {"T2": (t2, "base_s", "cross_fields"),
            "T4": (t4, "base_s", "fields")}

    doc = {"atomic_ms_per_field": 3.029, "t1_s": T1, "ks": {}, "thresholds": {}}
    for tname, (rows, bk, fk) in sets.items():
        doc["ks"][tname] = []
        for k in KS:
            r = min(rows, key=lambda x: x[bk] + k / 1000.0 * x[fk])
            wall = r[bk] + k / 1000.0 * r[fk]
            doc["ks"][tname].append({
                "k_ms": k, "partition": key_of(r), "fields": r[fk],
                "base_s": r[bk], "wall_s": wall, "speedup": T1 / wall,
                "passes": r.get("post_passes"), "imb": r.get("imb"),
            })
        doc["thresholds"][tname] = {}
        for label, target in TARGETS:
            th = threshold(rows, target, bk, fk)
            if th is None:
                doc["thresholds"][tname][label] = None
                continue
            k, r = th
            doc["thresholds"][tname][label] = {
                "k_ms": k, "reduction_x": 3.029 / k,
                "partition": key_of(r), "fields": r[fk], "base_s": r[bk],
                "passes": r.get("post_passes"), "imb": r.get("imb"),
            }

    mi = min(t4, key=lambda r: r["ideal"])
    ideal_work = mi["ideal"] * OP_NS * V / 1e9
    doc["ideal_one_pass"] = {
        "partition": key_of(mi), "fields": mi["fields"],
        "ideal_ops_per_cycle": mi["ideal"],
        "work_s": ideal_work, "barrier_s": BARRIER1,
        "wall_by_k": {str(k): ideal_work + BARRIER1 + k / 1000.0 * mi["fields"]
                      for k in KS},
        "g2_reachable": min(ideal_work + BARRIER1 + k / 1000.0 * mi["fields"]
                            for k in KS) <= 2.17,
    }
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps(doc, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
