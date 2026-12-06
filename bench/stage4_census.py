#!/usr/bin/env python3
"""Read-only Stage 4 census: reset slow-path bound, activation fanout, used bits."""

import argparse
import collections
import json
from pathlib import Path


def load(path):
    with open(path, "r") as f:
        return json.load(f)


def tree_ops(t):
    if not isinstance(t, dict) or "op" not in t:
        return 0
    return 1 + sum(tree_ops(a) for a in t.get("args", ()))


def leaves(t, out=None):
    if out is None:
        out = []
    if not isinstance(t, dict):
        return out
    if "node" in t:
        out.append(t["node"])
    elif "op" in t:
        for a in t.get("args", ()):
            leaves(a, out)
    return out


class Eir:
    def __init__(self, obj):
        self.obj = obj
        self.nodes = obj["nodes"]
        self.sinks = obj["sinks"]
        self.by_id = {n["id"]: n for n in self.nodes}
        self.vars = {v["id"]: v for v in obj["vars"]}
        self.groups = None
        self.group_of_node = {}
        self.group_of_sink = {}

    def load_groups(self, obj):
        self.groups = obj["groups"]
        self.group_of_node = dict(enumerate(obj["node_group"]))
        self.group_of_sink = dict(enumerate(obj["sink_group"]))

    def width(self, t):
        if "node" in t:
            return int(self.by_id[t["node"]]["width"])
        return int(t["width"])

    def used(self, tree, mask, out):
        """Accumulate per-node used-bit masks. mask is the used bits of tree."""
        if not isinstance(tree, dict):
            return
        if "node" in tree:
            nid = tree["node"]
            w = int(self.by_id[nid]["width"])
            out[nid] = out.get(nid, 0) | (mask & ((1 << w) - 1))
            return
        if "const" in tree:
            return
        op = tree.get("op")
        args = tree.get("args", ())
        widths = [self.width(a) for a in args]
        full = ((1 << int(tree["width"])) - 1)
        mask &= full
        if op == "slice":
            lsb = int(tree.get("lsb", 0))
            self.used(args[0], (mask << lsb) & ((1 << widths[0]) - 1), out)
            return
        if op == "zext":
            self.used(args[0], mask & ((1 << widths[0]) - 1), out)
            return
        if op == "sext":
            self.used(args[0], mask & ((1 << widths[0]) - 1), out)
            return
        if op == "concat":
            total = sum(widths)
            off = total
            for a, aw in zip(args, widths):
                off -= aw
                self.used(a, (mask >> off) & ((1 << aw) - 1), out)
            return
        if op == "replicate":
            aw = widths[0]
            count = int(tree.get("count", 1))
            m = 0
            for k in range(count):
                m |= (mask >> (k * aw)) & ((1 << aw) - 1)
            self.used(args[0], m, out)
            return
        if op == "mux":
            self.used(args[0], 1, out)
            for a, aw in zip(args[1:], widths[1:]):
                self.used(a, (1 << aw) - 1, out)
            return
        for a, aw in zip(args, widths):
            self.used(a, (1 << aw) - 1, out)


def sink_trees(s):
    k = s.get("kind")
    if k == "mem_write":
        return [s.get("addr"), s.get("data"), s.get("enable")]
    if k in ("fwrite", "display"):
        out = list(s.get("args", ()))
        if s.get("enable") is not None:
            out.append(s["enable"])
        return out
    return []


def field_nodes(e):
    out = []
    for n in e.nodes:
        if n["kind"] in ("input", "reg"):
            out.append(n["id"])
            continue
        if n.get("expr") is None:
            continue
        gid = e.group_of_node[n["id"]]
        ext = False
        for ref in leaves(n["expr"]):
            r = e.by_id.get(ref)
            if r and r["kind"] in ("comb", "mem_read") \
                    and e.group_of_node[ref] != gid:
                ext = True
                break
        out.append(n["id"]) if ext else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", required=True)
    ap.add_argument("--groups", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    e = Eir(load(args.eir))
    e.load_groups(load(args.groups))
    reset_name = e.obj.get("reset")
    reset_vars = {v["id"] for v in e.obj["vars"] if v.get("name") == reset_name}
    reset_nids = {n["id"] for n in e.nodes
                  if n["kind"] == "input" and n.get("var") in reset_vars}
    regs = [n for n in e.nodes if n["kind"] == "reg"]
    reset_regs = []
    for n in regs:
        t = n.get("expr")
        if t and t.get("op") == "mux":
            c = t["args"][0]
            if "node" in c and c["node"] in reset_nids:
                init = t["args"][1]
                val = t["args"][2]
                reset_regs.append((n["id"], init, val))
    total_ops = sum(tree_ops(n.get("expr")) + (1 if n["kind"] in
                    ("reg", "mem_read") else 0) for n in e.nodes
                    if n["kind"] != "input")
    reset_mux_ops = len(reset_regs)
    spy = {}
    for n in e.sinks:
        for t in sink_trees(n):
            if t is not None:
                e.used(t, (1 << e.width(t)) - 1, spy)
    gops = collections.Counter()
    greads = collections.defaultdict(lambda: collections.defaultdict(int))
    for g in e.groups:
        gid = g["id"]
        ops = 0
        for nid in g["nodes"]:
            n = e.by_id[nid]
            ops += tree_ops(n.get("expr")) + (1 if n["kind"] in
                                              ("reg", "mem_read") else 0)
        for sid in g["sinks"]:
            s = e.sinks[sid]
            for t in sink_trees(s):
                if t is not None:
                    ops += tree_ops(t)
            ops += 1
        gops[gid] = ops
        reads = greads[gid]
        for nid in g["nodes"]:
            n = e.by_id[nid]
            if n["kind"] == "input" or not n.get("expr"):
                continue
            e.used(n["expr"], (1 << e.width(n["expr"])) - 1, reads)
        for sid in g["sinks"]:
            for t in sink_trees(e.sinks[sid]):
                if t is not None:
                    e.used(t, (1 << e.width(t)) - 1, reads)
    state = [n for n in e.nodes if n["kind"] in ("input", "reg")]
    widths = collections.Counter()
    for n in state:
        w = int(n["width"])
        k = "<=8" if w <= 8 else "9-16" if w <= 16 else "17-32" \
            if w <= 32 else "33-64" if w <= 64 else "65-128" if w <= 128 \
            else ">128"
        widths[k] += 1
    fanout = collections.Counter()
    fanout_ops = collections.Counter()
    for nid in field_nodes(e):
        groups = set()
        for gid, reads in greads.items():
            if nid in reads:
                groups.add(gid)
        fanout[len(groups)] += 1
        cat = "0" if len(groups) == 0 else "1" if len(groups) == 1 \
            else "2" if len(groups) == 2 else "3-4" if len(groups) <= 4 \
            else "5-8" if len(groups) <= 8 else "9+"
        fanout_ops[cat] += sum(gops[g] for g in groups)
    bit_stats = []
    for n in state:
        w = int(n["width"])
        full = (1 << w) - 1
        masks = []
        for gid, reads in greads.items():
            m = reads.get(n["id"], 0)
            if m:
                masks.append((gid, m))
        narrow = [(g, m) for g, m in masks if m != full]
        union = 0
        for _, m in masks:
            union |= m
        pairwise = len(masks) >= 2 and all(
            (m1 & m2) == 0 for i, (_, m1) in enumerate(masks)
            for _, m2 in masks[i + 1:])
        bit_stats.append({
            "id": n["id"], "kind": n["kind"], "width": w,
            "groups": len(masks), "narrow_groups": len(narrow),
            "used_bits": bin(union).count("1"), "pairwise_disjoint": pairwise,
            "narrow_group_ops": sum(gops[g] for g, _ in narrow),
        })
    atom = {
        "regs": len(regs),
        "reset_input_nodes": sorted(reset_nids),
        "reset_root_mux_regs": len(reset_regs),
        "total_static_ops": total_ops,
        "reset_mux_ops": reset_mux_ops,
        "reset_share_of_static": (reset_mux_ops / total_ops
                                  if total_ops else 0),
        "state_width_hist": dict(widths),
        "field_fanout_groups": dict(fanout),
        "field_fanout_group_ops": dict(fanout_ops),
        "bit_stats": bit_stats,
        "group_ops": dict(gops),
    }
    with open(args.out, "w") as f:
        json.dump(atom, f, indent=1)
    print("regs", len(regs), "reset root mux", len(reset_regs),
          "static ops", total_ops,
          "reset share %.3f%%" % (100.0 * reset_mux_ops / total_ops))
    print("state width hist", dict(widths))
    print("field fanout groups", dict(sorted(fanout.items())))
    print("field fanout group ops", dict(fanout_ops))
    wide = [b for b in bit_stats if b["width"] > 32 and b["narrow_groups"]]
    print("wide(>32) state with narrow consumers", len(wide),
          "of", sum(1 for b in bit_stats if b["width"] > 32))
    dis = [b for b in bit_stats if b["pairwise_disjoint"] and b["width"] > 16]
    print("state >16 with pairwise-disjoint consumer masks", len(dis))
    print("top narrow_group_ops")
    for b in sorted(bit_stats, key=lambda x: -x["narrow_group_ops"])[:15]:
        print(" ", b)


if __name__ == "__main__":
    main()
