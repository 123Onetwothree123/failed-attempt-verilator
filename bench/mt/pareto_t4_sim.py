#!/usr/bin/env python3
"""Full-model T=4 evaluation of promising contiguous partitions.

The static Pareto (pareto_t4_static.py) ranks 18k contiguous triples by an
ideal active-work base. This selects the promising rows (best wall at each
cross-cost level, best balance, low cross) and evaluates them with the same
phase-replay model used for T=2, so the sensitivity table uses measured work
and pass counts instead of the ideal static base.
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
from sim_partition import (build_phase_cache, predict, read_trace,  # noqa: E402
                           runs_owner, summarize)

OP_NS = 0.1181
PRE_NS = 2.0
COMMIT_NS = 36.0
BARRIER = 222.0
T1 = 3.902


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--static", type=Path, required=True)
    ap.add_argument("--dag", type=Path, required=True)
    ap.add_argument("--full-trace", type=Path, required=True)
    ap.add_argument("--prefix-trace", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sample", type=int, default=2000)
    args = ap.parse_args(argv)

    static = json.loads(args.static.read_text())
    allrows = static["all"]
    picks = {}

    def add(rows):
        for r in rows:
            picks[tuple(r["cuts"])] = r

    for k in (3.029, 1.5, 0.6, 0.3, 0.1):
        add(sorted(allrows, key=lambda r: r["base"] + k / 1000.0 * r["fields"])[:20])
    add(sorted(allrows, key=lambda r: r["base"])[:15])
    add(sorted([r for r in allrows if r["fields"] < 500],
               key=lambda r: r["base"])[:15])
    add([r for r in allrows if r["cuts"][0] <= 0])

    full = read_trace(args.full_trace)
    pre = read_trace(args.prefix_trace, with_edges=True)
    cycles = np.arange(3827, pre.cycles.size)
    step = max(1, cycles.size // args.sample)
    cycles = cycles[::step][: args.sample]
    cache = build_phase_cache(pre, cycles)
    _obj, eir, _groups, model = load_model(args.eir, args.groups, 192)
    fo = field_info(eir, model, None, None)[6]
    dag = json.loads(args.dag.read_text())
    ops = np.asarray(dag["ops"], dtype=np.int64)
    n = len(ops)

    def cross_fields(owner):
        nf = 0
        for _nid, (w, readers, _cls) in fo.items():
            for r in readers:
                if owner[r] != owner[w]:
                    nf += 1
                    break
        return nf

    out = []
    for cuts, row in sorted(picks.items()):
        if cuts[0] <= 0:
            owner = runs_owner(n, 4, -cuts[0])
        else:
            owner = np.zeros(n, dtype=np.int32)
            a, b, c = cuts
            owner[a:b] = 1
            owner[b:c] = 2
            owner[c:] = 3
        owner = owner.astype(np.int32)
        sim = summarize(pre, owner, ops, 4, "optimistic", cache)
        pred = predict(sim, full.cycles.size, BARRIER, OP_NS, PRE_NS,
                       COMMIT_NS, 1)
        out.append({
            "cuts": list(cuts),
            "fields": cross_fields(owner),
            "base_s": pred["predicted_wall_pre_elided_s"],
            "work": sim["work_slowest_slice_ops_per_cycle"],
            "ideal": sim["ideal_slowest_slice_ops_per_cycle"],
            "pass_hist": sim["pass_hist_post"],
            "post_passes": sum(int(k) * v for k, v in
                               sim["pass_hist_post"].items())
            / sum(sim["pass_hist_post"].values()),
            "imb": sim["imbalance_max_over_mean"],
            "static_base": row["base"],
        })
    doc = {"t": 4, "min_ideal": min(out, key=lambda r: r["ideal"]),
           "candidates": out}
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print("min ideal", doc["min_ideal"])
    for r in sorted(out, key=lambda r: r["base_s"])[:10]:
        print(r["cuts"], "fields", r["fields"], "base", round(r["base_s"], 3),
              "work", round(r["work"]), "passes", round(r["post_passes"], 2),
              "imb", round(r["imb"], 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
