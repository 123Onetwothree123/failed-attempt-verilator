#!/usr/bin/env python3
"""T=2/T=4 partition Pareto for the g192+P7 trace.

Cross-slice cost is calibrated to M2's measured T=2 poll wall (10.871 s for the
K=64 owner map, 2,810 cross fields): the model's base wall (work + barrier +
serial) is subtracted and the remainder is charged per cross field. The same
per-field cost is then used to predict every candidate; this deliberately does
not use the optimistic 2.1 us/phase microbench number.
"""

from __future__ import annotations

import argparse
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
BARRIER = {2: 100.0, 4: 222.0}
T1 = 3.902


def cross_fields(fo, owner):
    n = 0
    for _nid, (w, readers, _cls) in fo.items():
        for r in readers:
            if owner[r] != owner[w]:
                n += 1
                break
    return n


def slice_ops(owner, evals, ops, t_count):
    tot = np.zeros(t_count)
    for q in range(t_count):
        m = owner == q
        tot[q] = float((evals[m] * ops[m]).sum())
    return tot


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--dag", type=Path, required=True)
    ap.add_argument("--full-trace", type=Path, required=True)
    ap.add_argument("--prefix-trace", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sample", type=int, default=2000)
    ap.add_argument("--t", type=int, default=2)
    ap.add_argument("--m2-wall", type=float, default=10.871)
    ap.add_argument("--m2-fields", type=int, default=2810)
    args = ap.parse_args(argv)

    dag = json.loads(args.dag.read_text())
    n = dag["n_groups"]
    ops = np.asarray(dag["ops"], dtype=np.int64)
    full = read_trace(args.full_trace)
    pre = read_trace(args.prefix_trace, with_edges=True)
    evals = full.eval_count.astype(np.float64)
    cycles = np.arange(3827, pre.cycles.size)
    step = max(1, cycles.size // args.sample)
    cycles = cycles[::step][: args.sample]
    cache = build_phase_cache(pre, cycles)
    _obj, eir, _groups, model = load_model(args.eir, args.groups, 192)
    fo = field_info(eir, model, None, None)[6]
    t_count = args.t
    barrier = BARRIER[t_count]

    def eval_owner(name, owner, rule):
        sl = np.asarray(owner, dtype=np.int32)
        sim = summarize(pre, sl, ops, t_count, "optimistic", cache)
        pred = predict(sim, full.cycles.size, barrier, OP_NS, PRE_NS,
                       COMMIT_NS, 1)
        cf = cross_fields(fo, sl)
        so = slice_ops(sl, evals, ops, t_count)
        return {
            "name": name, "rule": rule, "cross_fields": cf,
            "base_s": pred["predicted_wall_pre_elided_s"],
            "work": sim["work_slowest_slice_ops_per_cycle"],
            "pass_hist": sim["pass_hist_post"],
            "post_passes": sum(int(k) * v for k, v in
                               sim["pass_hist_post"].items())
            / sum(sim["pass_hist_post"].values()),
            "imb": sim["imbalance_max_over_mean"],
            "idle": sim["idle_slice_fraction"],
            "slice_ops": [float(x) for x in so],
            "static_imb": float(so.max() / (so.sum() / t_count)),
            "owner": sl.tolist(),
        }

    cands = []
    if t_count == 2:
        for cut in range(8, n, 8):
            owner = (np.arange(n) >= cut).astype(np.int32)
            cands.append(eval_owner(
                f"cut{cut}", owner, f"contiguous cut at group {cut}"))
    else:
        # T=4 coarse contiguous scan: every 8 words, 3 cuts on a 4-word grid
        grid = list(range(8, n - 8, 16))
        # use only a coarse set of triples around the observed balance points
        triples = []
        for a in grid[::3]:
            for b in grid[::5]:
                if b <= a:
                    continue
                for c in grid[::5]:
                    if c <= b:
                        continue
                    triples.append((a, b, c))
        triples = triples[:4000]
        for a, b, c in triples:
            owner = np.zeros(n, dtype=np.int32)
            owner[a:b] = 1
            owner[b:c] = 2
            owner[c:] = 3
            cands.append(eval_owner(f"cut{a}_{b}_{c}", owner,
                                    f"contiguous {a}/{b}/{c}"))
    for k in (16, 32, 48, 64, 96):
        owner = runs_owner(n, t_count, k)
        cands.append(eval_owner(f"K{k}", owner,
                                f"{k} runs, r -> slice r%{t_count}"))
    skew = json.loads(Path("/tmp/part_skew795.json").read_text())
    skew_owner = skew["owner"] if isinstance(skew, dict) else skew
    cands.append(eval_owner("skew", skew_owner, "794+1 pre-P7 skew"))

    # calibrate per-field cost on the K=64 point
    k64 = next(c for c in cands if c["name"] == "K64")
    k_field = (args.m2_wall - k64["base_s"]) / args.m2_fields
    for c in cands:
        c["wall_s"] = c["base_s"] + k_field * c["cross_fields"]
        c["speedup"] = T1 / c["wall_s"]
        c["predicted_cross_s"] = k_field * c["cross_fields"]
    cands.sort(key=lambda c: c["wall_s"])
    best = cands[0]
    doc = {
        "t": t_count,
        "calibration": {
            "k64_base_s": k64["base_s"],
            "m2_wall_s": args.m2_wall,
            "m2_fields": args.m2_fields,
            "k_field_ms": k_field * 1000.0,
            "k_field_ns_per_field_cycle": k_field * 1e9
            / full.cycles.size,
        },
        "best": {k: v for k, v in best.items() if k != "owner"},
        "top": [{k: v for k, v in c.items() if k not in ("owner", "pass_hist")}
                for c in cands[:15]],
        "candidates": [{k: v for k, v in c.items() if k != "owner"}
                       for c in cands],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print("calibration", json.dumps(doc["calibration"], indent=1))
    print("best", json.dumps(doc["best"], indent=1))
    for c in cands[:15]:
        print(f"{c['name']:16s} fields={c['cross_fields']:5d} "
              f"base={c['base_s']:5.2f} cross={c['predicted_cross_s']:5.2f} "
              f"wall={c['wall_s']:5.2f} speedup={c['speedup']:4.2f} "
              f"passes={c['post_passes']:.2f} imb={c['imb']:.2f} "
              f"static_imb={c['static_imb']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
