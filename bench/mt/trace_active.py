#!/usr/bin/env python3
"""Parse GSIM MT activation traces (gen/eir/codegen.py --profile-mt).

Trace layout (little endian):

    header: b"GMT1" u32 version u32 n_groups u32 n_words u16 ops[n_groups] u8 full
    per cycle: u32 cycle
      per settle record (pre, post):
        u8 phase u32 n_edges u32 n_eval u32 n_left u64 ops
        full mode only: u8 seed[n_words] u8 eval[n_words] u16 edges[2*n_edges]
    trailer: b"TRL1" u64 leftover_total u64 eval_count[n_groups]
             u32 pair_count[n_groups*n_groups]

The count mode omits seeds, eval masks and edge lists; it still records the
per-settle counters and the whole-run eval/pair counters.
"""

from __future__ import annotations

import argparse
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MAGIC = b"GMT1"
TRAILER = b"TRL1"
REC_FIXED = 21


@dataclass
class Trace:
    path: Path
    version: int
    n_groups: int
    n_words: int
    ops: np.ndarray
    full: bool
    cycles: np.ndarray
    phase: np.ndarray          # (n_cycles, 2)
    n_edges: np.ndarray        # (n_cycles, 2)
    n_eval: np.ndarray         # (n_cycles, 2)
    n_left: np.ndarray         # (n_cycles, 2)
    ops_eval: np.ndarray       # (n_cycles, 2)
    seed: np.ndarray | None    # (n_cycles, 2, n_words) uint8
    evalm: np.ndarray | None   # (n_cycles, 2, n_words) uint8
    edge_off: np.ndarray | None  # (n_cycles*2+1,) int64 into edges
    edge_src: np.ndarray | None
    edge_dst: np.ndarray | None
    leftover_total: int
    eval_count: np.ndarray
    pair_count: np.ndarray
    extra: dict = field(default_factory=dict)

    def popcount_words(self, words: np.ndarray) -> np.ndarray:
        return np.unpackbits(words, axis=-1).sum(axis=-1)


def read_trace(path: Path, with_edges: bool = True) -> Trace:
    raw = Path(path).read_bytes()
    if raw[:4] != MAGIC:
        raise ValueError(f"{path}: bad magic {raw[:4]!r}")
    version, n_groups, n_words = struct.unpack_from("<III", raw, 4)
    off = 16
    ops = np.frombuffer(raw, dtype="<u2", count=n_groups, offset=off).copy()
    off += 2 * n_groups
    full = bool(raw[off])
    off += 1

    trl = len(raw) - (4 + 8 + 8 * n_groups + 4 * n_groups * n_groups)
    if trl < off or raw[trl:trl + 4] != TRAILER:
        raise ValueError(f"{path}: missing trailer")
    body = raw[off:trl]

    if not full:
        n_cycles = len(body) // (4 + 2 * REC_FIXED)
        arr = np.frombuffer(body, dtype=np.uint8, count=n_cycles * 46)
        arr = arr.reshape(n_cycles, 46)
        cycles = np.ascontiguousarray(arr[:, :4]).view("<u4").ravel().copy()
        phase = np.empty((n_cycles, 2), dtype=np.uint8)
        n_edges = np.empty((n_cycles, 2), dtype=np.uint32)
        n_eval = np.empty((n_cycles, 2), dtype=np.uint32)
        n_left = np.empty((n_cycles, 2), dtype=np.uint32)
        ops_eval = np.empty((n_cycles, 2), dtype=np.uint64)
        for k, base in enumerate((4, 25)):
            phase[:, k] = arr[:, base]
            n_edges[:, k] = np.ascontiguousarray(arr[:, base + 1:base + 5]) \
                .view("<u4").ravel()
            n_eval[:, k] = np.ascontiguousarray(arr[:, base + 5:base + 9]) \
                .view("<u4").ravel()
            n_left[:, k] = np.ascontiguousarray(arr[:, base + 9:base + 13]) \
                .view("<u4").ravel()
            ops_eval[:, k] = np.ascontiguousarray(arr[:, base + 13:base + 21]) \
                .view("<u8").ravel()
        seed = evalm = edge_off = edge_src = edge_dst = None
    else:
        cycle_vals = []
        recs = []
        seeds = []
        evals = []
        srcs: list[np.ndarray] = []
        dsts: list[np.ndarray] = []
        pos = 0
        blen = len(body)
        while pos < blen:
            cyc = struct.unpack_from("<I", body, pos)[0]
            pos += 4
            cycle_vals.append(cyc)
            for _k in range(2):
                phase_k, ne, nv, left, o = struct.unpack_from("<BIIIQ", body, pos)
                pos += REC_FIXED
                recs.append((phase_k, ne, nv, left, o))
                seeds.append(body[pos:pos + n_words])
                pos += n_words
                evals.append(body[pos:pos + n_words])
                pos += n_words
                if ne:
                    pairs = np.frombuffer(body, dtype="<u2", count=2 * ne,
                                          offset=pos).reshape(ne, 2)
                    srcs.append(pairs[:, 0].astype(np.int16))
                    dsts.append(pairs[:, 1].astype(np.int16))
                    pos += 4 * ne
        n_cycles = len(cycle_vals)
        cycles = np.asarray(cycle_vals, dtype=np.uint32)
        recs_arr = np.asarray(recs, dtype=np.int64)
        phase = recs_arr[:, 0].astype(np.uint8).reshape(n_cycles, 2)
        n_edges = recs_arr[:, 1].astype(np.uint32).reshape(n_cycles, 2)
        n_eval = recs_arr[:, 2].astype(np.uint32).reshape(n_cycles, 2)
        n_left = recs_arr[:, 3].astype(np.uint32).reshape(n_cycles, 2)
        ops_eval = recs_arr[:, 4].astype(np.uint64).reshape(n_cycles, 2)
        seed = np.frombuffer(b"".join(seeds), dtype=np.uint8) \
            .reshape(n_cycles * 2, n_words).reshape(n_cycles, 2, n_words)
        evalm = np.frombuffer(b"".join(evals), dtype=np.uint8) \
            .reshape(n_cycles * 2, n_words).reshape(n_cycles, 2, n_words)
        counts = n_edges.reshape(-1).astype(np.int64)
        edge_off = np.zeros(counts.size + 1, dtype=np.int64)
        np.cumsum(counts, out=edge_off[1:])
        if srcs:
            edge_src = (np.concatenate(srcs)[: int(edge_off[-1])]
                        if with_edges else None)
            edge_dst = (np.concatenate(dsts)[: int(edge_off[-1])]
                        if with_edges else None)
        else:
            edge_src = np.zeros(0, dtype=np.int16)
            edge_dst = np.zeros(0, dtype=np.int16)

    tr = trl
    leftover_total = struct.unpack_from("<Q", raw, tr + 4)[0]
    eval_count = np.frombuffer(raw, dtype="<u8", count=n_groups,
                               offset=tr + 12).copy()
    pair_off = tr + 12 + 8 * n_groups
    pair_count = np.frombuffer(raw, dtype="<u4", count=n_groups * n_groups,
                               offset=pair_off).reshape(n_groups, n_groups).copy()
    return Trace(Path(path), version, n_groups, n_words, ops, full, cycles,
                 phase, n_edges, n_eval, n_left, ops_eval, seed, evalm,
                 edge_off, edge_src, edge_dst, leftover_total, eval_count,
                 pair_count)


def _pct(values: np.ndarray) -> dict:
    if values.size == 0:
        return {}
    q = np.percentile(values, [50, 90, 99, 100])
    return {"mean": float(values.mean()), "p50": float(q[0]),
            "p90": float(q[1]), "p99": float(q[2]), "max": float(q[3])}


def summary(tr: Trace, edge_ref: Trace | None = None) -> dict:
    ng = tr.n_groups
    out: dict = {
        "path": str(tr.path),
        "n_groups": ng,
        "n_words": tr.n_words,
        "mode": "full" if tr.full else "count",
        "n_cycles": int(tr.cycles.size),
        "first_cycle": int(tr.cycles[0]),
        "last_cycle": int(tr.cycles[-1]),
        "total_ops": int(tr.ops_eval.sum()),
        "ops_per_cycle": float(tr.ops_eval.sum() / tr.cycles.size),
        "leftover_total": int(tr.leftover_total),
        "settle": [],
        "group_eval": {
            "min": int(tr.eval_count.min()),
            "mean": float(tr.eval_count.mean()),
            "max": int(tr.eval_count.max()),
            "never_evaluated": int((tr.eval_count == 0).sum()),
        },
        "pair": {
            "nonzero_pairs": int((tr.pair_count > 0).sum()),
            "total": int(tr.pair_count.sum()),
            "max": int(tr.pair_count.max()),
        },
    }
    seeds = tr.popcount_words(tr.seed) if tr.seed is not None else None
    evals = tr.popcount_words(tr.evalm) if tr.evalm is not None else None
    for k, name in enumerate(("pre", "post")):
        n_eval = tr.n_eval[:, k]
        ops = tr.ops_eval[:, k]
        bad, bad_edges = (records_needing_second_pass(tr, k)
                          if tr.full else (0, 0))
        entry = {
            "phase": name,
            "calls": int(n_eval.size),
            "pass_hist": ({"1": int(n_eval.size)} if bad == 0 else
                          {"1": int(n_eval.size) - bad, "2+": bad}),
            "second_pass_records": int(bad),
            "second_pass_edges": int(bad_edges),
            "groups_evaluated": int(n_eval.sum()),
            "ops_evaluated": int(ops.sum()),
            "ops_share": float(ops.sum() / max(1, tr.ops_eval.sum())),
            "leftover_words": int(tr.n_left[:, k].sum()),
            "eval_per_call": _pct(n_eval.astype(np.float64)),
            "ops_per_call": _pct(ops.astype(np.float64)),
            "edges_per_call": _pct(tr.n_edges[:, k].astype(np.float64)),
        }
        if seeds is not None:
            entry["seed_groups"] = _pct(seeds[:, k].astype(np.float64))
            entry["eval_minus_seed"] = int(
                (evals[:, k].astype(np.int64) - seeds[:, k]).sum())
            entry["eval_targets_missing"] = bad_edges
        out["settle"].append(entry)

    fo = tr.pair_count.sum(axis=1)
    fi = tr.pair_count.sum(axis=0)
    out["static_fanout_active"] = {
        "top_out": [{"group": int(g), "edges": int(fo[g])}
                    for g in np.argsort(fo)[-10:][::-1]],
        "top_in": [{"group": int(g), "edges": int(fi[g])}
                   for g in np.argsort(fi)[-10:][::-1]],
    }
    return out


def records_needing_second_pass(tr: Trace, phase_k: int) -> tuple[int, int]:
    """Count settle records whose activation target was not evaluated.

    A nonzero count means the frozen single pass is not exact for that record:
    the target group is earlier in traversal order than its producer or the
    target bit was left set.  Returns (bad_records, bad_edges).
    """
    if tr.edge_src is None:
        return -1, -1
    flat_eval = tr.evalm.reshape(-1, tr.n_words)
    bad_records = 0
    bad_edges = 0
    for rec in range(phase_k, tr.n_edges.size, 2):
        lo, hi = tr.edge_off[rec], tr.edge_off[rec + 1]
        if lo == hi:
            continue
        dst = tr.edge_dst[lo:hi]
        src = tr.edge_src[lo:hi]
        words = flat_eval[rec]
        bits = (words[dst >> 3] >> (dst & 7)) & 1
        miss = int((bits == 0).sum()) + int((dst <= src).sum())
        if miss:
            bad_records += 1
            bad_edges += miss
    return bad_records, bad_edges


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--trace", type=Path, required=True)
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--no-edges", action="store_true")
    args = p.parse_args(argv)
    tr = read_trace(args.trace, with_edges=not args.no_edges)
    doc = summary(tr)
    text = json.dumps(doc, indent=2, sort_keys=True)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
