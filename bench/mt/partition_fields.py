#!/usr/bin/env python3
"""Cross-slice field counts for the partitions produced by sim_partition.py."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO))

from dag import field_info, load_model  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--sim", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cap", type=int, default=192)
    args = ap.parse_args(argv)

    _obj, eir, _groups, model = load_model(args.eir, args.groups, args.cap)
    (_out, _in, _cc, _pair_readers, _fp, _back, fields) = field_info(
        eir, model, None, None)

    sim = json.loads(args.sim.read_text())
    doc = {}
    for key, res in sim["results"].items():
        if "owner" in res and res["owner"] is not None:
            sl = list(res["owner"])
            ranges = res.get("ranges")
        else:
            ranges = res["ranges"]
            sl = [0] * model.n_groups
            for q, (lo, hi) in enumerate(ranges):
                for g in range(lo, hi):
                    sl[g] = q
        cross_fields = 0
        cross_cls = Counter()
        cross_widths = []
        cross_reads = 0
        cross_pairs = 0
        matrix = Counter()
        for nid, (w, readers, cls) in fields.items():
            hit = False
            for r in readers:
                if sl[r] != sl[w]:
                    hit = True
                    cross_reads += 1
                    cross_pairs += 1
                    matrix[(sl[w], sl[r])] += 1
            if hit:
                cross_fields += 1
                cross_cls[cls] += 1
                if cls > 0:
                    cross_widths.append(int(eir.node(nid)["width"]))
        doc[key] = {
            "ranges": ranges,
            "cross_fields": cross_fields,
            "cross_fields_cls": {str(k): v for k, v in sorted(cross_cls.items())},
            "cross_widths": sorted(cross_widths),
            "cross_field_reads": cross_reads,
            "cross_group_pairs": cross_pairs,
            "matrix": {f"{a}->{b}": v for (a, b), v in sorted(matrix.items())},
        }
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    for key in sorted(doc):
        d = doc[key]
        print(f"{key:40s} fields={d['cross_fields']:5d} "
              f"cls={d['cross_fields_cls']} reads={d['cross_field_reads']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
