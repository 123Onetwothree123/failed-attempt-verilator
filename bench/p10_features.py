#!/usr/bin/env python3
"""P10 structural/dynamic feature extraction for cost model + autotune.

Reads one EIR, one groups file and (optionally) the generated model's
stats.json / pass-profile stderr, and writes a single JSON feature record.
No build, no execution unless --profile is given.
"""

import argparse
import json
import re
import statistics
import sys

PURE_OPS = None


def load(path):
    with open(path) as f:
        return json.load(f)


def _iter_tree(tree):
    stack = [tree]
    while stack:
        cur = stack.pop()
        yield cur
        if "op" in cur:
            stack.extend(reversed(cur.get("args", ())))


def _op_hist(trees):
    hist = {}
    widths = {}
    for tree in trees:
        if not tree:
            continue
        for cur in _iter_tree(tree):
            if "op" not in cur:
                continue
            name = cur["op"]
            hist[name] = hist.get(name, 0) + 1
            w = int(cur.get("width", 0))
            widths[w] = widths.get(w, 0) + 1
    return hist, widths


def _sink_trees(s):
    kind = s.get("kind")
    if kind == "mem_write":
        return [s.get("addr"), s.get("data"), s.get("enable")]
    if kind in ("fwrite", "display"):
        out = list(s.get("args", []))
        if s.get("enable") is not None:
            out.append(s["enable"])
        return out
    return []


def _refs(tree):
    out = []
    if not tree:
        return out
    for cur in _iter_tree(tree):
        if "node" in cur:
            out.append(cur["node"])
    return out


def structural(eir_path, groups_path, model_dir=None):
    eir = load(eir_path)
    grp = load(groups_path)
    nodes = eir["nodes"]
    sinks = eir.get("sinks", [])
    node_by_id = {n["id"]: n for n in nodes}

    group_of_node = {}
    group_of_sink = {}
    for g in grp["groups"]:
        for nid in g.get("nodes", []):
            group_of_node[nid] = g["id"]
        for sid in g.get("sinks", []):
            group_of_sink[sid] = g["id"]

    # Same field rule as gen/eir/codegen.py _choose_inline: inputs and regs
    # live in state arrays; a comb/mem_read node is a field when consumed
    # outside its group or driving a top-level output.
    refs_by_node = {}
    consumers = {}
    for n in nodes:
        if n.get("expr") is None:
            continue
        refs = _refs(n["expr"])
        refs_by_node[n["id"]] = refs
        for ref in refs:
            consumers.setdefault(ref, []).append(("node", n["id"]))
    refs_by_sink = {}
    for sid, s in enumerate(sinks):
        refs = []
        for t in _sink_trees(s):
            refs.extend(_refs(t))
        refs_by_sink[sid] = refs
        for ref in refs:
            consumers.setdefault(ref, []).append(("sink", sid))

    top_driver = set()
    for vid in eir.get("outputs", []):
        for n in nodes:
            if n.get("var") == vid and n["kind"] in ("comb", "mem_read"):
                top_driver.add(n["id"])

    def consumer_group(ckind, cid):
        if ckind == "node":
            return group_of_node.get(cid, -1)
        return group_of_sink.get(cid, -1)

    is_field = {}
    for n in nodes:
        nid = n["id"]
        if n["kind"] in ("input", "reg"):
            is_field[nid] = False
            continue
        gid = group_of_node.get(nid, -1)
        ext = any(consumer_group(k, c) != gid
                  for k, c in consumers.get(nid, []))
        is_field[nid] = ext or (nid in top_driver)

    # Per-group input/output field sets.
    n_groups = len(grp["groups"])
    out_fields = [set() for _ in range(n_groups)]
    in_fields = [set() for _ in range(n_groups)]
    in_state = [set() for _ in range(n_groups)]
    group_ops = [0] * n_groups
    for n in nodes:
        nid = n["id"]
        gid = group_of_node.get(nid, -1)
        if gid < 0:
            continue
        if is_field.get(nid):
            out_fields[gid].add(nid)
        if n.get("expr") is not None:
            group_ops[gid] += 1 + sum(
                1 for cur in _iter_tree(n["expr"]) if "op" in cur)
            for ref in refs_by_node.get(nid, []):
                rg = group_of_node.get(ref, -1)
                if rg == gid:
                    continue
                rn = node_by_id.get(ref, {})
                if is_field.get(ref):
                    in_fields[gid].add(ref)
                elif rn.get("kind") in ("input", "reg"):
                    in_state[gid].add(ref)
    for sid, s in enumerate(sinks):
        gid = group_of_sink.get(sid, -1)
        if gid < 0:
            continue
        for t in _sink_trees(s):
            group_ops[gid] += sum(1 for cur in _iter_tree(t)
                                  if "op" in cur) if t else 0
        for ref in refs_by_sink.get(sid, []):
            rg = group_of_node.get(ref, -1)
            if rg == gid:
                continue
            rn = node_by_id.get(ref, {})
            if is_field.get(ref):
                in_fields[gid].add(ref)
            elif rn.get("kind") in ("input", "reg"):
                in_state[gid].add(ref)

    all_trees = [n.get("expr") for n in nodes]
    for s in sinks:
        all_trees.extend(_sink_trees(s))
    op_hist, width_hist = _op_hist(all_trees)

    widths = [int(n.get("width", 1)) for n in nodes]
    cls_hist = {}
    for w in widths:
        c = 0 if w <= 64 else (1 if w <= 128 else 2)
        cls_hist[str(c)] = cls_hist.get(str(c), 0) + 1
    wide_ops = 0
    for tree in all_trees:
        if not tree:
            continue
        for cur in _iter_tree(tree):
            if "op" in cur and int(cur.get("width", 0)) > 64:
                wide_ops += 1

    def stats(vals):
        vals = sorted(vals)
        if not vals:
            return {"min": 0, "median": 0, "max": 0, "mean": 0.0}
        return {"min": vals[0], "median": statistics.median(vals),
                "max": vals[-1], "mean": round(sum(vals) / len(vals), 3)}

    out = {
        "eir": str(eir_path),
        "groups": str(groups_path),
        "M": sum(1 for n in nodes) + len(sinks),
        "M_comb": sum(1 for n in nodes if n["kind"] in ("comb", "mem_read")),
        "M_state": sum(1 for n in nodes if n["kind"] in ("input", "reg")),
        "M_sink": len(sinks),
        "R": sum(1 for n in nodes if n["kind"] == "reg"),
        "F": _tree_ops(all_trees),
        "n_fields": sum(1 for n in nodes if is_field.get(n["id"])),
        "groups": n_groups,
        "active_words": _active_words(eir, grp),
        "C": _cut_edges(nodes, sinks, group_of_node, group_of_sink,
                        refs_by_node, refs_by_sink),
        "op_hist": dict(sorted(op_hist.items())),
        "width_hist": {str(k): v for k, v in sorted(width_hist.items())},
        "width_class_hist": dict(sorted(cls_hist.items())),
        "wide_ops": wide_ops,
        "group_ops": stats(group_ops),
        "group_in_fields": stats([len(x) for x in in_fields]),
        "group_out_fields": stats([len(x) for x in out_fields]),
        "group_in_state": stats([len(x) for x in in_state]),
        "group_in_out_total": stats([len(in_fields[i]) + len(out_fields[i])
                                     for i in range(n_groups)]),
    }
    if model_dir:
        try:
            with open(model_dir + "/stats.json") as f:
                ms = json.load(f)
            for key in ("M", "F", "n_fields", "C", "C_state", "groups",
                        "active_words", "represented_ops", "M_comb",
                        "M_state", "R", "M_sink"):
                if key in ms:
                    out[key] = ms[key]
            import os
            mp = os.path.join(model_dir, "model.cpp")
            if os.path.isfile(mp):
                out["model_bytes"] = os.path.getsize(mp)
        except OSError:
            pass
    return out


def _tree_ops(trees):
    n = 0
    for tree in trees:
        if not tree:
            continue
        n += sum(1 for cur in _iter_tree(tree) if "op" in cur)
    return n


def _cut_edges(nodes, sinks, group_of_node, group_of_sink, refs_by_node,
               refs_by_sink):
    cross = 0
    for nid, refs in refs_by_node.items():
        pg = group_of_node.get(nid, -1)
        for ref in refs:
            if ref in group_of_node and group_of_node[ref] != pg:
                cross += 1
    for sid, refs in refs_by_sink.items():
        sg = group_of_sink.get(sid, -1)
        for ref in refs:
            if ref in group_of_node and group_of_node[ref] != sg:
                cross += 1
    return cross


def _active_words(eir, grp):
    # Upper bound used for the plan; codegen stats.json is authoritative when
    # present.  Groups map to active words only after codegen, so use the
    # group count rounded to 8-bit words when no stats are available.
    return (len(grp["groups"]) + 7) // 8


def parse_profile(path):
    """Parse --pass-profile stderr (PASSSTAT/REGSTAT/GCOUNT/FHIST/BITFREQ)."""
    out = {}
    with open(path) as f:
        for line in f:
            if line.startswith("PASSSTAT "):
                out.update({k: int(v) for k, v in
                            re.findall(r"(steps|settles|dup)=(\d+)", line)})
                for name, vals in re.findall(r"(\w+)\[([^\]]+)\]", line):
                    out[name] = {k: int(v) for k, v in
                                 (p.split("=") for p in vals.split())}
            elif line.startswith("REGSTAT "):
                out.update({k: int(v) for k, v in
                            re.findall(r"(\w+)=(\d+)", line)})
            elif line.startswith("GCOUNT"):
                out["gcount"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("FHIST"):
                out["fhist"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("BITFREQ"):
                out["bitfreq"] = [int(x) for x in line.split()[1:]]
    return out


def dynamic(profile_path, settle_words=4, active_words=None):
    d = parse_profile(profile_path)
    steps = d.get("steps", 0) or 1
    pre = d.get("pre", {})
    post = d.get("post", {})
    gcount = d.get("gcount", [])
    n_groups = len(gcount) or 1
    checks = (pre.get("words", 0) + pre.get("bits", 0)
              + post.get("words", 0) + post.get("bits", 0))
    ops = pre.get("ops", 0) + post.get("ops", 0)
    execs = pre.get("exec", 0) + post.get("exec", 0)
    active = sum(1 for x in gcount if x > 0)
    settle = d.get("settles", 0)
    # settle() calls one chunk function per settle_words active words.
    words = active_words if active_words is not None else len(gcount)
    chunks = max(1, (words + settle_words - 1) // settle_words) if words else 0
    changes = d.get("changes", 0)
    evals = d.get("evals", 0)
    return {
        "steps": steps,
        "A": round(ops / steps, 3),
        "exec": round(execs / steps, 3),
        "active_groups": active,
        "active_group_frac": round(active / n_groups, 4),
        "checks": round(checks / steps, 3),
        "pre_checks": round((pre.get("words", 0) + pre.get("bits", 0))
                            / steps, 3),
        "post_checks": round((post.get("words", 0) + post.get("bits", 0))
                             / steps, 3),
        "changes": round(changes / steps, 3),
        "evals": round(evals / steps, 3),
        "calls": round(settle / steps, 3),
        "chunk_calls": round(settle * chunks / steps, 3),
        "branches_est": round((checks + execs + changes) / steps, 3),
        "settles": settle,
        "dup": d.get("dup", 0),
        "left_words": d.get("left_words", 0),
        "gcount": gcount,
        "fhist": d.get("fhist", []),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", required=True)
    ap.add_argument("--groups", required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--settle-chunk", type=int, default=4)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    out = {"structure": structural(args.eir, args.groups, args.model)}
    if args.profile:
        out["dynamic"] = dynamic(args.profile, args.settle_chunk)
    text = json.dumps(out, sort_keys=True, indent=1)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
