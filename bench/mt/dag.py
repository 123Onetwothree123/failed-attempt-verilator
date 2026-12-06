#!/usr/bin/env python3
"""Independent group-DAG, field and partition analysis for the frozen EIR model.

Only the per-group op weights are taken from gen.eir.codegen (the same weights
the profile build charges); all dependency, level, fanout, field and boundary
numbers are recomputed from out/eir/npc.eir.json and
out/eir/npc.groups.g320.json.

Usage:
  python3 bench/mt/dag.py --eir out/eir/npc.eir.json \
      --groups out/eir/npc.groups.g320.json --out bench/results/mt/dag.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import gen.eir.codegen as codegen  # noqa: E402
from gen.eir.codegen import _Eir, _Model, _load_groups  # noqa: E402

WORD = 8


def load_model(eir_path: Path, groups_path: Path, cap: int):
    obj = json.loads(Path(eir_path).read_text())
    eir = _Eir(obj)
    groups = _load_groups(str(groups_path), eir, cap)
    model = _Model(eir, groups, profile_mt="none")
    return obj, eir, groups, model


def build_graph(eir, model):
    n = model.n_groups
    value_pairs = set()
    leaf_edges = 0
    for node in eir.nodes:
        if node["kind"] == "input" or node.get("expr") is None:
            continue
        pg = model.group_of_node[node["id"]]
        for ref in eir.refs(node["expr"]):
            rn = eir.node(ref)
            if rn["kind"] in ("comb", "mem_read"):
                rg = model.group_of_node[ref]
                leaf_edges += 1
                if rg != pg:
                    value_pairs.add((rg, pg))
    for sid, sink in enumerate(eir.sinks):
        sg = model.group_of_sink[sid]
        for tree in model._sink_trees(sink):
            if tree is None:
                continue
            for ref in eir.refs(tree):
                rn = eir.node(ref)
                if rn["kind"] in ("comb", "mem_read"):
                    rg = model.group_of_node[ref]
                    leaf_edges += 1
                    if rg != sg:
                        value_pairs.add((rg, sg))
    preds = [set() for _ in range(n)]
    succs = [set() for _ in range(n)]
    for a, b in value_pairs:
        preds[b].add(a)
        succs[a].add(b)
    return sorted(value_pairs), preds, succs, leaf_edges


def levels_of(n, preds):
    level = [0] * n
    for g in range(n):
        for p in preds[g]:
            level[g] = max(level[g], level[p] + 1)
    return level


def components(n, edges):
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    return len({find(i) for i in range(n)})


def chain_ops(n, preds, ops):
    best = [0] * n
    prev = [-1] * n
    for g in range(n):
        best[g] = ops[g]
        for p in preds[g]:
            if best[p] + ops[g] > best[g]:
                best[g] = best[p] + ops[g]
                prev[g] = p
    end = max(range(n), key=lambda g: best[g])
    path = []
    g = end
    while g >= 0:
        path.append(g)
        g = prev[g]
    return best[end], list(reversed(path))


def wave_schedule(n, preds, ops, cap):
    """Greedy list schedule: earliest legal wave, first wave with capacity.

    cap is a per-wave work budget; cap <= 0 means no budget.  Waves are
    antichains of the dependency DAG, so this is exactly the barrier count of
    a level-synchronous scheme with a work-limited wave size.
    """
    wave = [0] * n
    load: list[int] = []
    for g in range(n):
        earliest = 0
        for p in preds[g]:
            earliest = max(earliest, wave[p] + 1)
        w = earliest
        while True:
            if w == len(load):
                load.append(0)
            if cap <= 0 or load[w] + ops[g] <= cap:
                break
            w += 1
        wave[g] = w
        load[w] += ops[g]
    return len(load), load


def field_info(eir, model, preds, succs):
    n = model.n_groups
    out_fields = [0] * n
    in_fields = [0] * n
    cross_consumers = [0] * n
    pair_readers: dict[tuple[int, int], int] = defaultdict(int)
    field_pairs = 0
    backward = 0
    fields: dict[int, tuple[int, list[int]]] = {}
    for node in eir.nodes:
        nid = node["id"]
        if node["kind"] in ("input", "reg"):
            continue
        if not model.field.get(nid):
            continue
        g = model.group_of_node[nid]
        readers = set()
        for ckind, cid in model.consumers.get(nid, []):
            cg = model._consumer_group(ckind, cid)
            if cg != g:
                readers.add(cg)
        if readers:
            out_fields[g] += 1
            cross_consumers[g] += len(readers)
            fields[nid] = (g, sorted(readers), codegen.clsv(int(node["width"])))
            for r in readers:
                field_pairs += 1
                pair_readers[(g, r)] += 1
                if r < g:
                    backward += 1
    for node in eir.nodes:
        if node["kind"] == "input" or node.get("expr") is None:
            continue
        g = model.group_of_node[node["id"]]
        seen = set()
        for ref in eir.refs(node["expr"]):
            rn = eir.node(ref)
            if rn["kind"] in ("comb", "mem_read"):
                rg = model.group_of_node[ref]
                if rg != g:
                    seen.add(ref)
        in_fields[g] += len(seen)
    for sid, sink in enumerate(eir.sinks):
        g = model.group_of_sink[sid]
        seen = set()
        for tree in model._sink_trees(sink):
            if tree is None:
                continue
            for ref in eir.refs(tree):
                rn = eir.node(ref)
                if rn["kind"] in ("comb", "mem_read"):
                    rg = model.group_of_node[ref]
                    if rg != g:
                        seen.add(ref)
        in_fields[g] += len(seen)
    return (out_fields, in_fields, cross_consumers, pair_readers, field_pairs,
            backward, fields)


def state_edges(eir, model):
    reg_pairs = set()
    input_pairs = set()
    for node in eir.nodes:
        if node["kind"] != "input" and node.get("expr") is not None:
            g = model.group_of_node[node["id"]]
            for ref in eir.refs(node["expr"]):
                rn = eir.node(ref)
                if rn["kind"] == "reg":
                    reg_pairs.add((model.group_of_node[ref], g))
                elif rn["kind"] == "input":
                    input_pairs.add((rn["var"], g))
    for sid, sink in enumerate(eir.sinks):
        g = model.group_of_sink[sid]
        for tree in model._sink_trees(sink):
            if tree is None:
                continue
            for ref in eir.refs(tree):
                rn = eir.node(ref)
                if rn["kind"] == "reg":
                    reg_pairs.add((model.group_of_node[ref], g))
                elif rn["kind"] == "input":
                    input_pairs.add((rn["var"], g))
    return sorted(reg_pairs), sorted(input_pairs)


def contiguous_partitions(n, ops, t):
    """Consecutive id ranges aligned to 8-group activity words.

    DP over word boundaries minimizes the maximum slice static ops.
    """
    n_words = (n + WORD - 1) // WORD
    weight = [sum(ops[w * WORD:(w + 1) * WORD]) for w in range(n_words)]
    inf = float("inf")
    dp = [[inf] * (n_words + 1) for _ in range(t + 1)]
    cut = [[0] * (n_words + 1) for _ in range(t + 1)]
    dp[0][0] = 0
    for k in range(1, t + 1):
        for i in range(k, n_words + 1):
            seg = 0
            for j in range(i - 1, k - 2, -1):
                seg += weight[j]
                val = max(dp[k - 1][j], seg)
                if val < dp[k][i]:
                    dp[k][i] = val
                    cut[k][i] = j
    bounds = [n_words]
    i = n_words
    for k in range(t, 0, -1):
        i = cut[k][i]
        bounds.append(i)
    bounds = list(reversed(bounds))
    ranges = []
    loads = []
    for a, b in zip(bounds, bounds[1:]):
        ranges.append((a * WORD, min(n, b * WORD)))
        loads.append(sum(weight[a:b]))
    return ranges, loads


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", type=Path, required=True)
    ap.add_argument("--groups", type=Path, required=True)
    ap.add_argument("--cap", type=int, default=320)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--words", type=int, default=WORD)
    args = ap.parse_args(argv)

    obj, eir, groups, model = load_model(args.eir, args.groups, args.cap)
    n = model.n_groups
    ops = [model.group_ops(g) for g in range(n)]
    edges, preds, succs, leaf_edges = build_graph(eir, model)
    level = levels_of(n, preds)
    level_count = max(level) + 1
    comps = components(n, edges)
    chain_len, chain_path = chain_ops(n, preds, ops)
    out_fields, in_fields, cross_consumers, pair_readers, field_pairs, backward, \
        field_info_map = field_info(eir, model, preds, succs)
    reg_pairs, input_pairs = state_edges(eir, model)

    fanout = [len(succs[g]) for g in range(n)]
    fanin = [len(preds[g]) for g in range(n)]
    fo_order = sorted(range(n), key=lambda g: (-fanout[g], g))
    fi_order = sorted(range(n), key=lambda g: (-fanin[g], g))

    level_rows = []
    for lv in range(level_count):
        gs = [g for g in range(n) if level[g] == lv]
        level_rows.append({
            "level": lv,
            "groups": len(gs),
            "ops": sum(ops[g] for g in gs),
            "group_ids": gs,
        })
    cross_level = Counter()
    for a, b in edges:
        cross_level[(level[a], level[b])] += 1

    waves = {}
    for label, cap in (("none", 0), ("t2_640", 640), ("t4_1280", 1280),
                       ("t8_2560", 2560), ("t4_4000", 4000)):
        count, wload = wave_schedule(n, preds, ops, cap)
        waves[label] = {"wave_count": count, "max_load": max(wload),
                        "mean_load": sum(wload) / len(wload)}

    supernodes = [{
        "group": g,
        "fanout_groups": fanout[g],
        "fanin_groups": fanin[g],
        "ops": ops[g],
        "out_fields": out_fields[g],
        "in_fields": in_fields[g],
        "cross_consumers": cross_consumers[g],
    } for g in fo_order if fanout[g] > 100]

    partitions = {}
    for t in (2, 4, 8):
        ranges, loads = contiguous_partitions(n, ops, t)
        slice_of = [0] * n
        for q, (lo, hi) in enumerate(ranges):
            for g in range(lo, hi):
                slice_of[g] = q
        cross = sum(1 for (w, r) in pair_readers if slice_of[w] != slice_of[r])
        cross_reads = sum(c for (w, r), c in pair_readers.items()
                          if slice_of[w] != slice_of[r])
        cross_value_edges = sum(1 for (a, b) in edges if slice_of[a] != slice_of[b])
        cross_fields = set()
        cross_cls = Counter()
        for nid, (w, readers, cls) in field_info_map.items():
            if any(slice_of[r] != slice_of[w] for r in readers):
                cross_fields.add(nid)
                cross_cls[cls] += 1
        matrix = Counter()
        for (w, r) in pair_readers:
            if slice_of[w] != slice_of[r]:
                matrix[(slice_of[w], slice_of[r])] += 1
        partitions[f"ops_t{t}"] = {
            "t": t,
            "ranges": ranges,
            "ops": loads,
            "max_ops": max(loads),
            "mean_ops": sum(loads) / len(loads),
            "cross_field_pairs": cross,
            "cross_field_reads": cross_reads,
            "cross_fields": len(cross_fields),
            "cross_fields_cls": {str(k): v for k, v in sorted(cross_cls.items())},
            "cross_value_edges": cross_value_edges,
            "matrix": {f"{a}->{b}": v for (a, b), v in sorted(matrix.items())},
        }

    doc = {
        "n_groups": n,
        "n_words": (n + WORD - 1) // WORD,
        "ops": ops,
        "ops_total": sum(ops),
        "value_edges": len(edges),
        "value_edge_list": edges,
        "value_leaf_edges": leaf_edges,
        "levels": level_count,
        "level_table": level_rows,
        "level_width_max": max(r["groups"] for r in level_rows),
        "level_ops_max": max(r["ops"] for r in level_rows),
        "components": comps,
        "chain_ops": chain_len,
        "chain_groups": chain_path,
        "chain_len": len(chain_path),
        "fanout": {"max": fanout[fo_order[0]], "group": fo_order[0],
                   "top": [{"group": g, "fanout": fanout[g]}
                           for g in fo_order[:12]]},
        "fanin": {"max": fanin[fi_order[0]], "group": fi_order[0],
                  "top": [{"group": g, "fanin": fanin[g]}
                          for g in fi_order[:12]]},
        "cross_level_edges": {f"{a}->{b}": v
                              for (a, b), v in sorted(cross_level.items())},
        "waves": waves,
        "fields": {
            "cross_group_pairs": field_pairs,
            "backward_pairs": backward,
            "out_fields_total": sum(out_fields),
            "in_fields_total": sum(in_fields),
            "out_fields": out_fields,
            "in_fields": in_fields,
            "cross_consumers": cross_consumers,
            "reg_pairs": len(reg_pairs),
            "reg_edges": reg_pairs,
            "input_pairs": len(input_pairs),
            "input_edges": input_pairs,
        },
        "supernodes": supernodes,
        "partitions": partitions,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in doc.items()
                      if k not in ("level_table", "ops", "fields",
                                   "partitions", "cross_level_edges",
                                   "supernodes", "chain_groups",
                                   "value_leaf_edges", "value_edge_list")},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
