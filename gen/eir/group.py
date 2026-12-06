"""Grouping of EIR nodes and sinks (Stage 2, E3).

Builds the value-dependency DAG over materialized nodes and sinks, applies the
hard contractions (outdeg=1, indeg=1, same-predecessor siblings) under a node
and/or op cap, orders the coarse groups topologically, runs a prefix DP with a
cut-edge, group-check and activity-amplification cost, then refines boundaries.

Input and reg state reads do not create ordering edges.  ``input`` nodes are
attached to the group of their first consumer after grouping; they are always
available leaves and never count toward the cap.  ``reg`` and ``mem_read``
nodes are group members.

Output is the ``gsim-sv-eir-groups`` artifact documented in docs/EIR.md
section 6.
"""

import argparse
import heapq
import json
from bisect import bisect_left

FORMAT = "gsim-sv-eir-groups"
VERSION = 1

W_CUT = 1000
W_CHECK = 100
W_AMP = 0
W_BOUND = 50

_OBJECTIVES = {
    "cut": {"cut": 1000, "check": 100, "amp": 0, "bound": 50},
    "amp": {"cut": 1000, "check": 100, "amp": 1, "bound": 50},
}

REFINE_PASSES = 8
CONTRACT_ROUNDS = 8


def load(path):
    with open(path, "r") as f:
        return json.load(f)


def save(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")


def tree_ops(tree):
    if not isinstance(tree, dict):
        return 0
    if "op" not in tree:
        return 0
    total = 1
    for arg in tree.get("args", ()):
        total += tree_ops(arg)
    return total


def tree_leaves(tree, out=None):
    if out is None:
        out = []
    if not isinstance(tree, dict):
        return out
    if "node" in tree:
        out.append(tree["node"])
    elif "op" in tree:
        for arg in tree.get("args", ()):
            tree_leaves(arg, out)
    return out


def _sink_trees(sink):
    kind = sink.get("kind")
    if kind == "mem_write":
        return [sink.get("addr"), sink.get("data"), sink.get("enable")]
    if kind in ("fwrite", "display"):
        return list(sink.get("args", ()))
    return []


def node_ops(node):
    kind = node.get("kind")
    if kind == "input":
        return 0
    ops = tree_ops(node.get("expr"))
    if kind in ("reg", "mem_read"):
        ops += 1
    return ops


def sink_ops(sink):
    ops = sum(tree_ops(t) for t in _sink_trees(sink) if t is not None)
    if sink.get("kind") in ("mem_write", "fwrite", "display"):
        ops += 1
    return ops


def _build_units(eir):
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    node_by_id = {n["id"]: n for n in nodes}
    units = {}
    seq = 0
    for node in nodes:
        if node.get("kind") == "input":
            continue
        key = ("n", node["id"])
        units[key] = {"kind": node["kind"], "ops": node_ops(node),
                      "seq": seq, "node": node}
        seq += 1
    for sink in sinks:
        key = ("s", sink["id"])
        units[key] = {"kind": sink.get("kind"), "ops": sink_ops(sink),
                      "seq": seq, "sink": sink}
        seq += 1

    edges = set()

    def collect(tree, consumer):
        for leaf in tree_leaves(tree):
            producer = node_by_id.get(leaf)
            if producer is None:
                continue
            if producer.get("kind") not in ("comb", "mem_read"):
                continue
            pkey = ("n", leaf)
            if pkey in units:
                edges.add((pkey, consumer))

    for node in nodes:
        if node.get("kind") == "input":
            continue
        collect(node.get("expr"), ("n", node["id"]))
    for sink in sinks:
        consumer = ("s", sink["id"])
        for tree in _sink_trees(sink):
            if tree is not None:
                collect(tree, consumer)
    return units, edges


class _Group(object):
    __slots__ = ("members", "preds", "succs", "size", "ops", "minseq")

    def __init__(self, key, info):
        self.members = [key]
        self.preds = set()
        self.succs = set()
        self.size = 1
        self.ops = info["ops"]
        self.minseq = info["seq"]


def _fits(a, b, cap, cap_ops):
    if a.size + b.size > cap:
        return False
    if cap_ops is not None and a.ops + b.ops > cap_ops:
        return False
    return True


def _merge_into(groups, parent, g_rep, s_rep):
    g = groups[g_rep]
    s = groups[s_rep]
    for p in list(g.preds):
        if p == s_rep:
            continue
        s.preds.add(p)
        gp = groups.get(p)
        if gp is not None:
            gp.succs.discard(g_rep)
            gp.succs.add(s_rep)
    for t in list(g.succs):
        if t == s_rep:
            continue
        s.succs.add(t)
        gt = groups.get(t)
        if gt is not None:
            gt.preds.discard(g_rep)
            gt.preds.add(s_rep)
    s.preds.discard(g_rep)
    s.succs.discard(g_rep)
    s.members.extend(g.members)
    s.size += g.size
    s.ops += g.ops
    if g.minseq < s.minseq:
        s.minseq = g.minseq
    for m in g.members:
        parent[m] = s_rep
    del groups[g_rep]


def _reps_by_seq(groups):
    return sorted(groups, key=lambda r: (groups[r].minseq, r))


def _pass_out1(groups, parent, cap, cap_ops):
    for rep in _reps_by_seq(groups):
        if rep not in groups:
            continue
        g = groups[rep]
        if len(g.succs) != 1:
            continue
        s = next(iter(g.succs))
        if s in groups and _fits(g, groups[s], cap, cap_ops):
            _merge_into(groups, parent, rep, s)


def _pass_in1(groups, parent, cap, cap_ops):
    for rep in _reps_by_seq(groups):
        if rep not in groups:
            continue
        g = groups[rep]
        if len(g.preds) != 1:
            continue
        p = next(iter(g.preds))
        if p in groups and _fits(g, groups[p], cap, cap_ops):
            _merge_into(groups, parent, rep, p)


def _pass_siblings(groups, parent, cap, cap_ops):
    by_pred = {}
    for rep in _reps_by_seq(groups):
        g = groups[rep]
        if len(g.preds) != 1:
            continue
        p = next(iter(g.preds))
        by_pred.setdefault(p, []).append(rep)
    for p in sorted(by_pred, key=lambda r: (groups[r].minseq, r)
                    if r in groups else (1 << 60, r)):
        cur = None
        for rep in by_pred[p]:
            if rep not in groups:
                continue
            if cur is None:
                cur = rep
                continue
            if cur in groups and _fits(groups[cur], groups[rep], cap, cap_ops):
                _merge_into(groups, parent, rep, cur)
            else:
                cur = rep


def _contract(units, edges, cap, cap_ops):
    groups = {}
    parent = {}
    for key, info in units.items():
        groups[key] = _Group(key, info)
        parent[key] = key
    for u, v in edges:
        if u != v:
            groups[u].succs.add(v)
            groups[v].preds.add(u)
    for _ in range(CONTRACT_ROUNDS):
        before = len(groups)
        _pass_out1(groups, parent, cap, cap_ops)
        _pass_in1(groups, parent, cap, cap_ops)
        _pass_siblings(groups, parent, cap, cap_ops)
        if len(groups) == before:
            break
    return groups


def _topo_groups(groups):
    indeg = {rep: len(g.preds) for rep, g in groups.items()}
    heap = []
    for rep, g in groups.items():
        if indeg[rep] == 0:
            heapq.heappush(heap, (g.minseq, rep))
    order = []
    while heap:
        _, rep = heapq.heappop(heap)
        order.append(rep)
        succs = sorted(groups[rep].succs,
                       key=lambda r: (groups[r].minseq, r))
        for s in succs:
            indeg[s] -= 1
            if indeg[s] == 0:
                heapq.heappush(heap, (groups[s].minseq, s))
    if len(order) != len(groups):
        raise AssertionError("coarse group graph is cyclic")
    return order


def _dp(ordered, groups, edges, cap, cap_ops, weights):
    n = len(ordered)
    sizes = [groups[r].size for r in ordered]
    ops = [groups[r].ops for r in ordered]
    index = {}
    for k, rep in enumerate(ordered):
        for member in groups[rep].members:
            index[member] = k

    out_ext = [0] * n
    incoming = {}
    for u, v in edges:
        ku = index[u]
        kv = index[v]
        if ku != kv:
            out_ext[ku] += 1
            incoming.setdefault(kv, []).append(ku)
    inc_keys = [None] * n
    inc_prefix = [None] * n
    for k in range(n):
        keys = sorted(incoming.get(k, ()))
        inc_keys[k] = keys
        pref = [0]
        for x in keys:
            pref.append(pref[-1] + 1)
        inc_prefix[k] = pref

    def incoming_from(k, lo):
        keys = inc_keys[k]
        i = bisect_left(keys, lo)
        return len(keys) - i

    max_out = {}
    for u, v in edges:
        ku = index[u]
        kv = index[v]
        if ku != kv:
            cur = max_out.get(u)
            if cur is None or kv > cur:
                max_out[u] = kv

    inf = float("inf")
    best = [inf] * (n + 1)
    back = [-1] * (n + 1)
    best[0] = 0
    w_cut = weights["cut"]
    w_check = weights["check"]
    w_amp = weights["amp"]
    w_bound = weights["bound"]
    for i in range(n):
        if best[i] == inf:
            continue
        acc_size = 0
        acc_ops = 0
        cut = 0
        boundary = 0
        hist = {}
        for j in range(i, n):
            if j > i:
                if acc_size + sizes[j] > cap:
                    break
                if cap_ops is not None and acc_ops + ops[j] > cap_ops:
                    break
            acc_size += sizes[j]
            acc_ops += ops[j]
            cut += out_ext[j] - incoming_from(j, i)
            boundary -= hist.get(j, 0)
            for member in groups[ordered[j]].members:
                ms = max_out.get(member)
                if ms is not None and ms > j:
                    boundary += 1
                    hist[ms] = hist.get(ms, 0) + 1
            span = j - i + 1
            cost = (w_cut * cut + w_check + w_amp * acc_ops * span
                    + w_bound * boundary)
            if best[i] + cost < best[j + 1]:
                best[j + 1] = best[i] + cost
                back[j + 1] = i

    boundaries = []
    idx = n
    while idx > 0:
        if back[idx] < 0:
            raise AssertionError("DP failed to cover the unit order")
        boundaries.append(idx)
        idx = back[idx]
    boundaries.reverse()
    result = []
    start = 0
    for end in boundaries:
        members = []
        for k in range(start, end):
            members.extend(groups[ordered[k]].members)
        result.append(members)
        start = end
    return result


def _unit_adjacency(units, edges):
    preds = {k: set() for k in units}
    succs = {k: set() for k in units}
    for u, v in edges:
        succs[u].add(v)
        preds[v].add(u)
    return preds, succs


def _topo_ok(unit, dst, group_of, preds, succs):
    for p in preds[unit]:
        if group_of[p] > dst:
            return False
    for s in succs[unit]:
        if group_of[s] < dst:
            return False
    return True


def _refine(groups, units, edges, cap, cap_ops):
    preds, succs = _unit_adjacency(units, edges)
    group_of = {}
    for gid, members in enumerate(groups):
        for member in members:
            group_of[member] = gid
    for _ in range(REFINE_PASSES):
        sizes = [len(g) for g in groups]
        ops = [sum(units[m]["ops"] for m in g) for g in groups]
        order = sorted(group_of, key=lambda u: (
            len(preds[u]) + len(succs[u]), -units[u]["seq"], u))
        moved = 0
        for unit in order:
            src = group_of.get(unit)
            if src is None or src >= len(groups):
                continue
            neigh = {}
            for nb in preds[unit]:
                g = group_of[nb]
                if g != src:
                    neigh[g] = neigh.get(g, 0) + 1
            for nb in succs[unit]:
                g = group_of[nb]
                if g != src:
                    neigh[g] = neigh.get(g, 0) + 1
            if not neigh:
                continue
            src_edges = 0
            for nb in preds[unit]:
                if group_of[nb] == src:
                    src_edges += 1
            for nb in succs[unit]:
                if group_of[nb] == src:
                    src_edges += 1
            best = None
            best_gain = 0
            for dst in sorted(neigh):
                if dst == src:
                    continue
                if sizes[dst] >= cap:
                    continue
                if cap_ops is not None and ops[dst] + units[unit]["ops"] > cap_ops:
                    continue
                if not _topo_ok(unit, dst, group_of, preds, succs):
                    continue
                gain = neigh[dst] - src_edges
                if gain > best_gain:
                    best_gain = gain
                    best = dst
            if best is None:
                continue
            groups[src].remove(unit)
            groups[best].append(unit)
            group_of[unit] = best
            sizes[src] -= 1
            sizes[best] += 1
            ops[src] -= units[unit]["ops"]
            ops[best] += units[unit]["ops"]
            moved += 1
        groups = [g for g in groups if g]
        if moved == 0:
            break
        group_of = {}
        for gid, members in enumerate(groups):
            for member in members:
                group_of[member] = gid
    return groups


def _input_consumers(eir):
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    node_by_id = {n["id"]: n for n in nodes}
    out = {n["id"]: [] for n in nodes if n.get("kind") == "input"}
    if not out:
        return out

    def add(tree, consumer):
        for leaf in tree_leaves(tree):
            n = node_by_id.get(leaf)
            if n is not None and n.get("kind") == "input":
                out[leaf].append(consumer)

    for node in nodes:
        if node.get("kind") == "input":
            continue
        add(node.get("expr"), ("n", node["id"]))
    for sink in sinks:
        for tree in _sink_trees(sink):
            if tree is not None:
                add(tree, ("s", sink["id"]))
    return out


def partition(eir, cap=35, cap_ops=None, objective="cut", weights=None):
    if cap < 1:
        cap = 1
    if weights is None:
        weights = _OBJECTIVES[objective]
    units, edges = _build_units(eir)
    coarse = _contract(units, edges, cap, cap_ops)
    ordered = _topo_groups(coarse)
    groups = _dp(ordered, coarse, edges, cap, cap_ops, weights)
    groups = _refine(groups, units, edges, cap, cap_ops)

    group_of = {}
    for gid, members in enumerate(groups):
        for member in members:
            if member in group_of:
                raise AssertionError("unit in two groups")
            group_of[member] = gid

    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    node_group = [None] * len(nodes)
    sink_group = [None] * len(sinks)
    for node in nodes:
        if node.get("kind") == "input":
            continue
        node_group[node["id"]] = group_of.get(("n", node["id"]))
    for sink in sinks:
        sink_group[sink["id"]] = group_of.get(("s", sink["id"]))

    consumers = _input_consumers(eir)
    if not groups:
        groups = [[]]
    for node in nodes:
        if node.get("kind") != "input":
            continue
        candidates = [group_of[k] for k in consumers.get(node["id"], ())
                      if k in group_of]
        gid = min(candidates) if candidates else 0
        node_group[node["id"]] = gid

    node_lists = [[] for _ in groups]
    sink_lists = [[] for _ in groups]
    for node in nodes:
        if node.get("kind") == "input":
            continue
        gid = node_group[node["id"]]
        if gid is None:
            raise AssertionError("node %d has no group" % node["id"])
        node_lists[gid].append(node["id"])
    for sink in sinks:
        gid = sink_group[sink["id"]]
        if gid is None:
            raise AssertionError("sink %d has no group" % sink["id"])
        sink_lists[gid].append(sink["id"])

    group_ops = [0] * len(groups)
    for member, gid in group_of.items():
        group_ops[gid] += units[member]["ops"]

    for u, v in edges:
        gu = group_of[u]
        gv = group_of[v]
        if gu > gv:
            raise AssertionError(
                "non-topological grouping: %s in group %d -> %s in group %d"
                % (u, gu, v, gv))

    cut = 0
    for u, v in edges:
        if group_of[u] != group_of[v]:
            cut += 1

    out_groups = []
    for gid in range(len(groups)):
        out_groups.append({"id": gid,
                           "nodes": sorted(node_lists[gid]),
                           "sinks": sorted(sink_lists[gid])})

    stats = {
        "groups": len(groups),
        "cut_edges": cut,
        "max_ops": max(group_ops) if group_ops else 0,
    }
    return {
        "format": FORMAT,
        "version": VERSION,
        "cap": cap,
        "node_group": node_group,
        "sink_group": sink_group,
        "groups": out_groups,
        "stats": stats,
    }


def state_cut_edges(eir, result):
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    node_by_id = {n["id"]: n for n in nodes}
    node_group = result["node_group"]
    sink_group = result["sink_group"]
    edges = set()

    def collect(tree, consumer_group):
        for leaf in tree_leaves(tree):
            n = node_by_id.get(leaf)
            if n is None or n.get("kind") not in ("input", "reg"):
                continue
            if node_group[leaf] != consumer_group:
                edges.add((("n", leaf), consumer_group))

    for node in nodes:
        if node.get("kind") == "input":
            continue
        collect(node.get("expr"), node_group[node["id"]])
    for sink in sinks:
        for tree in _sink_trees(sink):
            if tree is not None:
                collect(tree, sink_group[sink["id"]])
    return len(edges)


def group_ops(eir, result):
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    node_by_id = {n["id"]: n for n in nodes}
    ops = [0] * len(result["groups"])
    for gid, group in enumerate(result["groups"]):
        for nid in group["nodes"]:
            ops[gid] += node_ops(node_by_id[nid])
        for sid in group["sinks"]:
            for sink in sinks:
                if sink["id"] == sid:
                    ops[gid] += sink_ops(sink)
                    break
    return ops


def report(eir, result):
    ops = group_ops(eir, result)
    sizes = [len(g["nodes"]) + len(g["sinks"]) for g in result["groups"]]
    hist = {}
    for s in sizes:
        hist[s] = hist.get(s, 0) + 1
    return {
        "groups": result["stats"]["groups"],
        "cut_edges": result["stats"]["cut_edges"],
        "C_state": state_cut_edges(eir, result),
        "max_ops": result["stats"]["max_ops"],
        "avg_ops": round(sum(ops) / len(ops), 2) if ops else 0.0,
        "max_members": max(sizes) if sizes else 0,
        "avg_members": round(sum(sizes) / len(sizes), 2) if sizes else 0.0,
        "size_histogram": hist,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cap", type=int, default=35)
    ap.add_argument("--cap-ops", type=int, default=None)
    ap.add_argument("--objective", choices=sorted(_OBJECTIVES), default="cut")
    ap.add_argument("--w-cut", type=int, default=None)
    ap.add_argument("--w-check", type=int, default=None)
    ap.add_argument("--w-amp", type=int, default=None)
    ap.add_argument("--w-bound", type=int, default=None)
    ap.add_argument("--json-report", default=None)
    args = ap.parse_args(argv)

    eir = load(args.eir)
    weights = dict(_OBJECTIVES[args.objective])
    for name in ("cut", "check", "amp", "bound"):
        value = getattr(args, "w_" + name)
        if value is not None:
            weights[name] = value
    result = partition(eir, cap=args.cap, cap_ops=args.cap_ops,
                       objective=args.objective, weights=weights)
    save(args.out, result)
    info = report(eir, result)
    print(json.dumps(info, sort_keys=True, indent=2))
    if args.json_report:
        save(args.json_report, info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
