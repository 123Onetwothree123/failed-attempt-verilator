#!/usr/bin/env python3
"""Build the real-layout cross-slice edge schedule and line statistics for g192.

The schedule is replayed by bench/mt/cross_edge_real.cpp:
  inbox[4][4][104] (producer x target x word, 13 KB)
  fields[5201] (class-0 field array, 41 KB)

For each sampled post-settle phase the recorded cross-slice activation edges
(src group -> dst group) are mapped to one class-0 cross field with
writer=src, reader=dst. The schedule is one field/pending edge per recorded
activation; the trace does not record which of several fields changed, so the
line count is a lower bound (the static upper bound is also reported).
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trace_active import read_trace  # noqa: E402
from dag import field_info, load_model  # noqa: E402


def pct(a):
    if len(a) == 0:
        return {}
    q = np.percentile(a, [50, 90, 99, 100])
    return {"mean": float(np.mean(a)), "p50": float(q[0]), "p90": float(q[1]),
            "p99": float(q[2]), "max": float(q[3])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--trace", type=Path, required=True)
    ap.add_argument("--sim", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--sample", type=int, default=20000)
    ap.add_argument("--schedule-phases", type=int, default=5000)
    ap.add_argument("--first-program-cycle", type=int, default=3827)
    args = ap.parse_args(argv)

    sim = json.loads(args.sim.read_text())
    owner = np.asarray(sim["final_candidates"]["4"]["owner"], dtype=np.int32)
    n = len(owner)
    t_count = int(owner.max()) + 1
    n_words = (n + 7) // 8

    _obj, eir, _groups, model = load_model(args.eir, args.groups, 192)
    fields = field_info(eir, model, None, None)[6]
    edge_fields: dict[tuple[int, int], list[int]] = defaultdict(list)
    group_field = np.zeros(n, dtype=np.uint16)
    for nid, (w, readers, cls) in fields.items():
        if cls != 0:
            continue
        idx = int(model.field_idx[nid][1])
        for r in readers:
            if owner[r] != owner[w]:
                edge_fields[(w, r)].append(idx)
                if group_field[r] == 0 or idx < group_field[r]:
                    group_field[r] = idx
    static_lines = sorted({i // 8 for v in edge_fields.values() for i in v})

    tr = read_trace(args.trace, with_edges=True)
    program = np.arange(args.first_program_cycle, tr.cycles.size)
    step = max(1, program.size // args.sample)
    cycles = program[::step][: args.sample]

    lines_min = []
    lines_max = []
    words = []
    ptw = []
    edges_per_phase = []
    skipped = 0
    schedule = []
    for cyc in cycles:
        rec = int(cyc) * 2 + 1
        lo, hi = int(tr.edge_off[rec]), int(tr.edge_off[rec + 1])
        srcs = tr.edge_src[lo:hi]
        dsts = tr.edge_dst[lo:hi]
        lmin = set()
        lmax = set()
        wset = set()
        pset = set()
        edges = []
        for s, d in zip(srcs, dsts):
            s = int(s)
            d = int(d)
            if owner[s] == owner[d]:
                continue
            cand = edge_fields.get((s, d))
            if not cand:
                skipped += 1
                continue
            lmin.add(cand[0] // 8)
            for idx in cand:
                lmax.add(idx // 8)
            wset.add((int(owner[d]), d // 8))
            pset.add((int(owner[s]), int(owner[d]), d // 8))
            edges.append((int(owner[s]), int(owner[d]), d, cand[0]))
            if len(schedule) < args.schedule_phases:
                pass
        edges_per_phase.append(len(edges))
        lines_min.append(len(lmin))
        lines_max.append(len(lmax))
        words.append(len(wset))
        ptw.append(len(pset))
        if len(schedule) < args.schedule_phases:
            schedule.append(edges)

    doc = {
        "n_groups": n,
        "t_count": t_count,
        "n_words": n_words,
        "cross_fields_total": len(fields),
        "cross_fields_class0": sum(1 for _n, (_w, _r, cls) in fields.items()
                                   if cls == 0 and any(
                                       owner[r] != owner[_w]
                                       for r in _r)),
        "static_field_lines": len(static_lines),
        "sampled_phases": len(cycles),
        "edges_total": int(sum(edges_per_phase)),
        "edges_per_phase": pct(np.asarray(edges_per_phase, dtype=np.float64)),
        "skipped_non_class0_edges": skipped,
        "field_lines_min": pct(np.asarray(lines_min, dtype=np.float64)),
        "field_lines_max": pct(np.asarray(lines_max, dtype=np.float64)),
        "target_words": pct(np.asarray(words, dtype=np.float64)),
        "producer_target_words": pct(np.asarray(ptw, dtype=np.float64)),
        "owned_words": {str(q): len({int(g) // 8 for g in range(n)
                                     if owner[g] == q})
                        for q in range(t_count)},
        "schedule_phases": len(schedule),
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "line_stats.json").write_text(
        json.dumps(doc, indent=1, sort_keys=True) + "\n")

    sched = args.out_dir / "schedule.bin"
    with open(sched, "wb") as f:
        f.write(b"CES1")
        f.write(struct.pack("<IIII", len(schedule), n, n_words, 5201))
        f.write(owner.astype(np.uint8).tobytes())
        f.write(group_field.astype("<u2").tobytes())
        for edges in schedule:
            f.write(struct.pack("<I", len(edges)))
            for e in edges:
                f.write(struct.pack("<HHHH", *e))
    doc["schedule_bin"] = str(sched)
    print(json.dumps(doc, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
