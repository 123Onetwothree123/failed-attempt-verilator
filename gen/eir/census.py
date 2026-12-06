"""EIR census: size, tree shape, fanout, and a contiguous group fallback.

Usage:
  python3 -m gen.eir.census --eir out/eir/npc.eir.json \\
      --json-out out/eir/census.json
"""

import argparse
import json
import sys

from . import schema


SIZE_BUCKETS = (("0", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3-4", 3, 4),
                ("5-8", 5, 8), ("9-16", 9, 16), ("17-32", 17, 32),
                ("33-64", 33, 64), ("65+", 65, 1 << 30))

FAN_BUCKETS = (("0", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3-4", 3, 4),
               ("5-8", 5, 8), ("9-16", 9, 16), ("17-64", 17, 64),
               ("65+", 65, 1 << 30))


def _bucket(value, buckets):
    for name, low, high in buckets:
        if low <= value <= high:
            return name
    return buckets[-1][0]


def _hist(values, buckets):
    out = {}
    for name, _low, _high in buckets:
        out[name] = 0
    for value in values:
        out[_bucket(value, buckets)] += 1
    return out


def _trees(eir):
    for node in eir["nodes"]:
        if node.get("expr") is not None:
            yield "node", node["id"], node["expr"]
    for sink in eir["sinks"]:
        for key in ("addr", "data", "enable"):
            if key in sink:
                yield "sink", sink["id"], sink[key]
        for index, tree in enumerate(sink.get("args", ())):
            yield "sink", sink["id"], tree


def _contiguous_groups(eir, cap):
    nodes = eir["nodes"]
    sinks = eir["sinks"]
    node_group = [None] * len(nodes)
    sink_group = [None] * len(sinks)
    members = []
    for node in nodes:
        if node["kind"] == "input":
            continue
        members.append(("node", node["id"]))
    for sink in sinks:
        members.append(("sink", sink["id"]))
    groups = []
    for index, (kind, ident) in enumerate(members):
        gid = index // cap
        if kind == "node":
            node_group[ident] = gid
        else:
            sink_group[ident] = gid
        while len(groups) <= gid:
            groups.append({"id": len(groups), "nodes": [], "sinks": []})
        if kind == "node":
            groups[gid]["nodes"].append(ident)
        else:
            groups[gid]["sinks"].append(ident)
    return node_group, sink_group, groups, members


def census(eir, cap=35):
    """Return a deterministic census dictionary for ``eir``."""
    schema.validate_or_raise(eir)
    nodes = eir["nodes"]
    sinks = eir["sinks"]
    node_kind = [node["kind"] for node in nodes]
    refs = []
    tree_sizes = []
    tree_depths = []
    op_count = 0
    for kind, ident, tree in _trees(eir):
        tree_refs = schema.tree_node_refs(tree)
        refs.append((kind, ident, tree_refs))
        size = schema.tree_op_count(tree)
        op_count += size
        tree_sizes.append(size)
        tree_depths.append(schema.tree_depth(tree))

    node_fanout = [0] * len(nodes)
    for _kind, _ident, tree_refs in refs:
        for nid in tree_refs:
            node_fanout[nid] += 1

    node_group, sink_group, groups, _members = _contiguous_groups(eir, cap)
    cut = 0
    cut_state = 0
    cut_input = 0
    for kind, ident, tree_refs in refs:
        group = sink_group[ident] if kind == "sink" else node_group[ident]
        for nid in tree_refs:
            producer_kind = node_kind[nid]
            if producer_kind == "input":
                cut_input += 1
                continue
            producer_group = node_group[nid]
            if producer_group != group:
                if producer_kind == "reg":
                    cut_state += 1
                else:
                    cut += 1

    m_comb = sum(1 for kind in node_kind if kind in ("comb", "mem_read"))
    m_state = sum(1 for kind in node_kind if kind in ("input", "reg"))
    regs = sum(1 for kind in node_kind if kind == "reg")
    widths = [node["width"] for node in nodes]
    group_sizes = [len(group["nodes"]) + len(group["sinks"])
                   for group in groups]
    stats = {
        "F": op_count,
        "M": len(nodes) + len(sinks),
        "M_comb": m_comb,
        "M_state": m_state,
        "R": regs,
        "M_sink": len(sinks),
        "M_node": len(nodes),
        "nodes_by_kind": {kind: node_kind.count(kind)
                          for kind in schema.NODE_KINDS},
        "sinks_by_kind": {kind: sum(1 for sink in sinks
                                    if sink["kind"] == kind)
                          for kind in schema.SINK_KINDS},
        "G": len(groups),
        "cap": cap,
        "C": cut,
        "C_state": cut_state,
        "C_input": cut_input,
        "group_avg": round(sum(group_sizes) / max(1, len(group_sizes)), 3),
        "group_max": max(group_sizes, default=0),
        "max_tree_ops": max(tree_sizes, default=0),
        "max_tree_depth": max(tree_depths, default=0),
        "max_fanout": max(node_fanout, default=0),
        "tree_size_hist": _hist(tree_sizes, SIZE_BUCKETS),
        "tree_depth_hist": _hist(tree_depths, SIZE_BUCKETS),
        "fanout_hist": _hist(node_fanout, FAN_BUCKETS),
        "width_hist": _width_hist(widths),
        "max_width": max(widths, default=0),
    }
    return {
        "design": eir["design"],
        "policy": eir.get("stats", {}).get("policy"),
        "max_expr_ops": eir.get("stats", {}).get("max_expr_ops"),
        "stats": stats,
        "node_group": node_group,
        "sink_group": sink_group,
        "groups": groups,
    }


def _width_hist(widths):
    buckets = (("<=1", 1), ("2-8", 8), ("9-32", 32), ("33-64", 64),
               ("65-128", 128), (">128", 1 << 30))
    out = {name: 0 for name, _limit in buckets}
    for width in widths:
        for name, limit in buckets:
            if width <= limit:
                out[name] += 1
                break
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eir", required=True)
    parser.add_argument("--json-out")
    parser.add_argument("--groups-out")
    parser.add_argument("--cap", type=int, default=35)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    eir = schema.load(args.eir)
    result = census(eir, cap=args.cap)
    stats = result["stats"]
    if not args.quiet:
        for key in ("F", "M", "M_comb", "M_state", "R", "M_sink", "G",
                    "C", "C_state", "group_avg", "group_max",
                    "max_tree_ops", "max_tree_depth", "max_fanout"):
            print("%-16s %s" % (key, stats[key]))
        print("nodes_by_kind   %s" % stats["nodes_by_kind"])
        print("tree_size_hist  %s" % stats["tree_size_hist"])
        print("fanout_hist     %s" % stats["fanout_hist"])
    if args.json_out:
        payload = dict(result["stats"])
        payload["design"] = result["design"]
        payload["policy"] = result["policy"]
        payload["max_expr_ops"] = result["max_expr_ops"]
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
            handle.write("\n")
    if args.groups_out:
        groups = {
            "format": "gsim-sv-eir-groups",
            "version": 1,
            "cap": args.cap,
            "node_group": result["node_group"],
            "sink_group": result["sink_group"],
            "groups": result["groups"],
            "stats": {"groups": stats["G"], "cut_edges": stats["C"],
                      "max_ops": stats["group_max"]},
        }
        with open(args.groups_out, "w", encoding="utf-8") as handle:
            json.dump(groups, handle, separators=(",", ":"))
            handle.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
