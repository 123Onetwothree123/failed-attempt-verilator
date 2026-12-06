"""Supernode grouping for the GSIM-style SV backend (G2).

Reimplements the paper's construction (sections III-A): build the op DAG
(excluding const), hard-contract outdeg=1 / indeg=1 / same-pred siblings under
the size cap, topologically order the coarse groups, run a 1-D DP over
contiguous groups, then refine boundary ops between neighbouring groups.
"""

import heapq
from bisect import bisect_left

# DP objective weights, in integer units (one cut edge = DP_W_CUT). A span S
# of coarse groups becomes one final group and pays:
#   DP_W_CUT   * cut_edges(S)      edges with exactly one endpoint in S
#   DP_W_CHECK                    one group check per final group
#   DP_W_AMP   * groups(S)*ops(S)  activity amplification: one activation
#                                 evaluates every member, and the chance that
#                                 a merged group activates grows with the
#                                 number of merged coarse groups
#   DP_W_BOUND * boundary_values(S) values in S with a reader outside S,
#                                 i.e. values that must live in a field
# Measured on the NPC IR: any positive DP_W_AMP shrinks groups below the
# packing equilibrium and loses wall time (cap 35: 25.9 s versus 24.2 s for
# the packed layout), so the default keeps amplification at zero. The check
# and boundary terms shape ties without moving the packing equilibrium.
DP_W_CUT = 100
DP_W_CHECK = 20
DP_W_AMP = 0
DP_W_BOUND = 10

# Refinement stops after this many passes or when no move has positive gain.
DP_REFINE_PASSES = 8


class Partition:
    def __init__(self, groups, group_of, stats):
        self.groups = groups          # list of list[op id], topo order
        self.group_of = group_of      # op id -> group id
        self.stats = stats


def _data_op_ids(ir):
    return [o.id for o in ir.ops if not o.is_const and o.op != "unsupported"]


def _op_edges(ir, op_set):
    preds = {oid: [] for oid in op_set}
    succs = {oid: [] for oid in op_set}
    seen = set()
    for o in ir.ops:
        if o.is_const:
            continue
        for aid in list(o.args) + list(o.fmt_args):
            if aid not in op_set:
                continue
            key = (aid, o.id)
            if key in seen:
                continue
            seen.add(key)
            preds[o.id].append(aid)
            succs[aid].append(o.id)
    return preds, succs


def partition(ir, cap=35):
    opids = _data_op_ids(ir)
    op_set = set(opids)
    preds, succs = _op_edges(ir, op_set)

    class Group:
        __slots__ = ("rep", "members", "preds", "succs")

        def __init__(self, rep):
            self.rep = rep
            self.members = []
            self.preds = set()
            self.succs = set()

    groups = {}
    parent = {}
    for oid in opids:
        groups[oid] = Group(oid)
        groups[oid].members.append(oid)
        parent[oid] = oid
    for oid in opids:
        for p in preds[oid]:
            if parent[p] != parent[oid]:
                groups[parent[p]].succs.add(parent[oid])
                groups[parent[oid]].preds.add(parent[p])

    def merge_into(g_rep, s_rep):
        g = groups[g_rep]
        s = groups[s_rep]
        for p in list(g.preds):
            if p == s_rep:
                continue
            s.preds.add(p)
            if p in groups:
                groups[p].succs.discard(g_rep)
                groups[p].succs.add(s_rep)
        for t in list(g.succs):
            if t == s_rep:
                continue
            s.succs.add(t)
            if t in groups:
                groups[t].preds.discard(g_rep)
                groups[t].preds.add(s_rep)
        s.preds.discard(g_rep)
        s.succs.discard(g_rep)
        s.members.extend(g.members)
        for op in g.members:
            parent[op] = s_rep
        del groups[g_rep]

    def pass_out1():
        reps = list(groups.keys())
        for rep in reps:
            if rep not in groups:
                continue
            g = groups[rep]
            if len(g.succs) == 1:
                s = next(iter(g.succs))
                if s in groups and len(g.members) + len(groups[s].members) <= cap:
                    merge_into(rep, s)

    def pass_in1():
        reps = list(groups.keys())
        for rep in reps:
            if rep not in groups:
                continue
            g = groups[rep]
            if len(g.preds) == 1:
                p = next(iter(g.preds))
                if p in groups and len(g.members) + len(groups[p].members) <= cap:
                    merge_into(rep, p)

    def pass_siblings():
        by_pred = {}
        for rep in groups:
            g = groups[rep]
            if len(g.preds) == 1:
                p = next(iter(g.preds))
                by_pred.setdefault(p, []).append(rep)
        for p, siblings in by_pred.items():
            cur = None
            for rep in siblings:
                if rep not in groups:
                    continue
                if cur is None:
                    cur = rep
                    continue
                if len(groups[cur].members) + len(groups[rep].members) <= cap:
                    merge_into(rep, cur)
                else:
                    cur = rep

    pass_out1()
    pass_in1()
    pass_siblings()

    members_map = {rep: sorted(g.members) for rep, g in groups.items()}
    ordered = _topo_order(groups, members_map)

    final_groups = _dp(ordered, members_map, preds, succs, cap)
    final_groups = _refine(final_groups, preds, succs, cap)

    group_of = {}
    for gid, members in enumerate(final_groups):
        for op in members:
            group_of[op] = gid

    for u in opids:
        gu = group_of[u]
        for v in succs[u]:
            gv = group_of[v]
            if gu > gv:
                raise AssertionError(
                    "non-topological grouping: op %d in group %d feeds op %d "
                    "in group %d" % (u, gu, v, gv))

    stats = _stats(final_groups, preds, succs, len(opids))
    return Partition(final_groups, group_of, stats)


def _topo_order(groups, members_map):
    indeg = {rep: len(g.preds) for rep, g in groups.items()}
    heap = []
    for rep, g in groups.items():
        if indeg[rep] == 0:
            heapq.heappush(heap, (members_map[rep][0], rep))
    order = []
    while heap:
        _, rep = heapq.heappop(heap)
        order.append(rep)
        for s in groups[rep].succs:
            indeg[s] -= 1
            if indeg[s] == 0:
                heapq.heappush(heap, (members_map[s][0], s))
    return order


def _dp(ordered, members_map, preds, succs, cap):
    n = len(ordered)
    sizes = [len(members_map[rep]) for rep in ordered]

    group_index = {}
    for idx, rep in enumerate(ordered):
        for op in members_map[rep]:
            group_index[op] = idx

    out_ext = [0] * n
    inc_keys = [[] for _ in range(n)]
    inc_prefix = [[] for _ in range(n)]
    max_succ = {}
    for k in range(n):
        out = 0
        cnt = {}
        for op in members_map[ordered[k]]:
            ms = -1
            for sid in succs[op]:
                sg = group_index[sid]
                if sg > ms:
                    ms = sg
                if sg != k:
                    out += 1
            max_succ[op] = ms
            for pid in preds[op]:
                sg = group_index[pid]
                if sg != k:
                    cnt[sg] = cnt.get(sg, 0) + 1
        out_ext[k] = out
        keys = sorted(cnt)
        inc_keys[k] = keys
        pref = [0]
        for x in keys:
            pref.append(pref[-1] + cnt[x])
        inc_prefix[k] = pref

    def incoming_from(k, lo):
        i = bisect_left(inc_keys[k], lo)
        return inc_prefix[k][-1] - inc_prefix[k][i]

    INF = float("inf")
    T = [INF] * (n + 1)
    back = [-1] * (n + 1)
    T[0] = 0
    for i in range(n):
        if T[i] == INF:
            continue
        acc = 0
        cut = 0
        boundary = 0
        hist = {}
        for j in range(i, n):
            acc += sizes[j]
            if acc > cap:
                break
            cut += out_ext[j] - incoming_from(j, i)
            boundary -= hist.get(j, 0)
            for op in members_map[ordered[j]]:
                ms = max_succ[op]
                if ms > j:
                    boundary += 1
                hist[ms] = hist.get(ms, 0) + 1
            k = j - i + 1
            span_cost = (DP_W_CUT * cut + DP_W_CHECK
                         + DP_W_AMP * k * acc + DP_W_BOUND * boundary)
            if T[i] + span_cost < T[j + 1]:
                T[j + 1] = T[i] + span_cost
                back[j + 1] = i

    boundaries = []
    idx = n
    while idx > 0:
        boundaries.append(idx)
        idx = back[idx]
    boundaries.reverse()

    final_groups = []
    start = 0
    for end in boundaries:
        members = []
        for k in range(start, end):
            members.extend(members_map[ordered[k]])
        members.sort()
        final_groups.append(members)
        start = end
    return final_groups


def _refine(groups, preds, succs, cap):
    groups = [sorted(g) for g in groups]
    for _ in range(DP_REFINE_PASSES):
        group_of = {}
        for gid, members in enumerate(groups):
            for op in members:
                group_of[op] = gid
        sizes = [len(g) for g in groups]
        moved = 0
        order = sorted(group_of, key=lambda o: (len(preds[o]) + len(succs[o]),
                                               -o))
        for op in order:
            src = group_of[op]
            if src >= len(groups):
                continue
            neigh = {}
            for nb in preds[op] + succs[op]:
                g = group_of[nb]
                if g == src:
                    continue
                neigh[g] = neigh.get(g, 0) + 1
            if not neigh:
                continue
            src_edges = 0
            for nb in preds[op] + succs[op]:
                if group_of[nb] == src:
                    src_edges += 1
            best = None
            best_gain = 0
            for dst, edges in neigh.items():
                if sizes[dst] >= cap:
                    continue
                if not _topo_ok(op, dst, group_of, preds, succs):
                    continue
                gain = edges - src_edges
                if gain > best_gain:
                    best_gain = gain
                    best = dst
            if best is None:
                continue
            groups[src].remove(op)
            groups[best].append(op)
            groups[best].sort()
            group_of[op] = best
            sizes[src] -= 1
            sizes[best] += 1
            moved += 1
        if any(len(g) == 0 for g in groups):
            groups = [g for g in groups if g]
        if moved == 0:
            break
    return groups


def _topo_ok(op, dst, group_of, preds, succs):
    for p in preds[op]:
        if group_of[p] > dst:
            return False
    for s in succs[op]:
        if group_of[s] < dst:
            return False
    return True


def _stats(groups, preds, succs, n_data_ops):
    sizes = [len(g) for g in groups]
    hist = {}
    for s in sizes:
        hist[s] = hist.get(s, 0) + 1
    group_of = {}
    for gid, members in enumerate(groups):
        for op in members:
            group_of[op] = gid
    cut = 0
    boundary = 0
    for op in group_of:
        ext = False
        for s in succs[op]:
            if group_of[s] != group_of[op]:
                cut += 1
                ext = True
        if ext:
            boundary += 1
    return {
        "n_groups": len(groups),
        "avg_ops": round(sum(sizes) / len(groups), 2) if groups else 0.0,
        "max_ops": max(sizes) if sizes else 0,
        "cut_edges": cut,
        "boundary_values": boundary,
        "size_histogram": hist,
        "n_data_ops": n_data_ops,
    }


def print_stats(stats):
    import json
    print(json.dumps(stats, sort_keys=True, indent=2))
