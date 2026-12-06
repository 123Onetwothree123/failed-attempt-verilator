"""EIR -> C++ codegen: fused straight-line expressions in few large settle bodies.

Reads a gsim-sv-eir file (docs/EIR.md) and optional groups, and emits a
self-contained model.h/model.cpp implementing the GsimModel ABI used by
bench/npc_main.cpp and the Stage 1 harness.  Nodes are materialized values;
single-use same-group comb nodes are substituted into their consumer's
expression.  All group bodies are emitted inline in a small number of settle
range functions, not one function per group.
"""

import argparse
import json
import os

_ACTIVE_WIDTH = 8
_WORDS_PER_FUNC = 4
_MAX_INLINE_OPS = 24

_CXX_KEYWORDS = {
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor",
    "bool", "break", "case", "catch", "char", "char16_t", "char32_t", "class",
    "compl", "const", "constexpr", "const_cast", "continue", "decltype",
    "default", "delete", "do", "double", "dynamic_cast", "else", "enum",
    "explicit", "export", "extern", "false", "float", "for", "friend", "goto",
    "if", "inline", "int", "long", "mutable", "namespace", "new", "noexcept",
    "not", "not_eq", "nullptr", "operator", "or", "or_eq", "private",
    "protected", "public", "register", "reinterpret_cast", "return", "short",
    "signed", "sizeof", "static", "static_assert", "static_cast", "struct",
    "switch", "template", "this", "thread_local", "throw", "true", "try",
    "typedef", "typeid", "typename", "union", "unsigned", "using", "virtual",
    "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
}


def clsv(width):
    if width <= 64:
        return 0
    if width <= 128:
        return 1
    return (width + 63) // 64


def _type_of(c):
    if c == 0:
        return "uint64_t"
    if c == 1:
        return "gs_u128"
    return "GsimWideT<%d>" % c


def _arr_of(c):
    if c == 0:
        return "fv64_"
    if c == 1:
        return "fv128_"
    return "fvW%d_" % c


def _arr_a_of(c):
    if c == 0:
        return "fv64a_"
    if c == 1:
        return "fv128a_"
    return "fvW%da_" % c


def _zero_of(c):
    if c <= 1:
        return "0"
    return "GsimWideT<%d>{}" % c


def sanitize(name, used):
    out = []
    for ch in name:
        out.append(ch if (ch.isalnum() or ch == "_") else "_")
    text = "".join(out)
    if not text:
        text = "v"
    if text[0].isdigit():
        text = "_" + text
    if text in _CXX_KEYWORDS:
        text = "v_" + text
    base = text
    i = 1
    while text in used:
        text = "%s_%d" % (base, i)
        i += 1
    used.add(text)
    return text


def cxx_string(text):
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) >= 127:
            out.append("\\%03o" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _mask_lit(width):
    return (1 << width) - 1


def _wrap(expr, width):
    if width >= 64:
        return "((uint64_t)(%s))" % expr
    return "((uint64_t)((%s) & 0x%XULL))" % (expr, _mask_lit(width))


def _lit(value, width, cls):
    v = int(value) & _mask_lit(width) if width > 0 else 0
    if cls == 0:
        return "((uint64_t)0x%XULL)" % v
    if cls == 1:
        return "(((gs_u128)0x%016XULL << 64) | (gs_u128)0x%016XULL)" % (
            (v >> 64) & _mask_lit(64), v & _mask_lit(64))
    words = []
    for i in range(cls):
        words.append("0x%016XULL" % ((v >> (64 * i)) & _mask_lit(64)))
    return "GsimWideT<%d>{{%s}}" % (cls, ", ".join(words))


def _const_value(text):
    try:
        return int(str(text), 10)
    except ValueError:
        return int(str(text), 0)


def _load_json(path):
    with open(path, "r") as f:
        return json.load(f)


class _Eir:
    def __init__(self, obj):
        self.obj = obj
        self.design = obj.get("design", "top")
        self.vars = [dict(v) for v in obj.get("vars", [])]
        self.var_by_id = {v["id"]: v for v in self.vars}
        self.nodes = [dict(n) for n in obj.get("nodes", [])]
        self.sinks = [dict(s) for s in obj.get("sinks", [])]
        self.outputs = list(obj.get("outputs", []))
        self.stats = dict(obj.get("stats", {}))
        for i, n in enumerate(self.nodes):
            if "id" not in n:
                n["id"] = i
        for i, s in enumerate(self.sinks):
            if "id" not in s:
                s["id"] = i
        self.node_by_id = {n["id"]: n for n in self.nodes}

    def node(self, nid):
        return self.node_by_id[nid]

    def var(self, vid):
        return self.var_by_id[vid]

    def tree_width(self, t):
        if "node" in t:
            return self.node(t["node"])["width"]
        return int(t["width"])

    def tree_signed(self, t):
        if "node" in t:
            return bool(self.node(t["node"]).get("signed", False))
        return bool(t.get("signed", False))

    def walk(self, t, visit):
        visit(t)
        if "op" in t:
            for a in t.get("args", []):
                self.walk(a, visit)

    def refs(self, t):
        out = []

        def visit(x):
            if "node" in x:
                out.append(x["node"])
        self.walk(t, visit)
        return out


def _fallback_groups(eir, cap):
    cap = max(1, int(cap))
    order = []
    for n in eir.nodes:
        if n["kind"] != "input":
            order.append(("node", n["id"]))
    for i, s in enumerate(eir.sinks):
        order.append(("sink", i))
    groups = []
    for start in range(0, len(order), cap):
        chunk = order[start:start + cap]
        groups.append({
            "id": len(groups),
            "nodes": [x[1] for x in chunk if x[0] == "node"],
            "sinks": [x[1] for x in chunk if x[0] == "sink"],
        })
    return groups


def _try_e3_groups(eir, cap):
    try:
        from . import group as group_mod
    except Exception:
        return None
    for name in ("group_eir", "group", "partition"):
        fn = getattr(group_mod, name, None)
        if fn is None:
            continue
        for call in (
                lambda: fn(eir.obj, cap=cap),
                lambda: fn(eir.obj, cap),
                lambda: fn(eir.nodes, eir.sinks, cap=cap)):
            try:
                res = call()
            except TypeError:
                continue
            except Exception:
                return None
            return _groups_from_result(res)
    return None


def _groups_from_result(res):
    if res is None:
        return None
    if isinstance(res, dict):
        if isinstance(res.get("groups"), list):
            return res["groups"]
        if isinstance(res.get("node_group"), list):
            return _groups_from_arrays(res["node_group"],
                                       res.get("sink_group", []))
        return None
    groups = getattr(res, "groups", None)
    if groups is not None:
        return groups
    ng = getattr(res, "node_group", None)
    if ng is not None:
        return _groups_from_arrays(ng, getattr(res, "sink_group", []))
    return None


def _groups_from_arrays(node_group, sink_group):
    by_id = {}
    for nid, gid in enumerate(node_group):
        if gid is None or int(gid) < 0:
            continue
        gid = int(gid)
        by_id.setdefault(gid, {"id": gid, "nodes": [], "sinks": []})
        by_id[gid]["nodes"].append(nid)
    for sid, gid in enumerate(sink_group):
        if gid is None or int(gid) < 0:
            continue
        gid = int(gid)
        by_id.setdefault(gid, {"id": gid, "nodes": [], "sinks": []})
        by_id[gid]["sinks"].append(sid)
    return [by_id[k] for k in sorted(by_id)]


def _load_groups(path, eir, cap):
    if path == "auto":
        groups = _try_e3_groups(eir, cap)
        if groups is None:
            groups = _fallback_groups(eir, cap)
    else:
        obj = _load_json(path)
        if isinstance(obj, dict) and isinstance(obj.get("groups"), list):
            groups = obj["groups"]
        elif isinstance(obj, dict) and isinstance(obj.get("node_group"), list):
            groups = _groups_from_arrays(obj["node_group"],
                                         obj.get("sink_group", []))
        elif isinstance(obj, list):
            groups = obj
        else:
            raise ValueError("unrecognised groups file: %s" % path)
    clean = []
    for gid, g in enumerate(groups):
        nodes = sorted(int(x) for x in g.get("nodes", []))
        sinks = [int(x) for x in g.get("sinks", [])]
        clean.append({"id": gid, "nodes": nodes, "sinks": sinks})
    return clean


def _reorder_groups_by_heat(eir, groups, heat):
    import heapq
    n = len(groups)
    gid_of = {}
    for gid, g in enumerate(groups):
        for nid in g["nodes"]:
            gid_of[nid] = gid
    preds = [set() for _ in range(n)]
    succs = [set() for _ in range(n)]
    for gid, g in enumerate(groups):
        trees = []
        for nid in g["nodes"]:
            tree = eir.node(nid).get("expr")
            if tree is not None:
                trees.append(tree)
        for sid in g["sinks"]:
            for key in ("addr", "data", "enable"):
                tree = eir.sinks[sid].get(key)
                if isinstance(tree, dict):
                    trees.append(tree)
        for tree in trees:
            for ref in eir.refs(tree):
                rn = eir.node(ref)
                if rn["kind"] not in ("comb", "mem_read"):
                    continue
                pg = gid_of.get(ref)
                if pg is not None and pg != gid:
                    preds[gid].add(pg)
                    succs[pg].add(gid)
    indeg = [len(x) for x in preds]
    heap = [(-heat[gid] if gid < len(heat) else 0, gid, gid)
            for gid in range(n) if indeg[gid] == 0]
    heapq.heapify(heap)
    order = []
    while heap:
        _neg, gid, _tie = heapq.heappop(heap)
        order.append(gid)
        for s in sorted(succs[gid]):
            indeg[s] -= 1
            if indeg[s] == 0:
                h = heat[s] if s < len(heat) else 0
                heapq.heappush(heap, (-h, s, s))
    if len(order) != n:
        raise ValueError("group graph is not acyclic")
    new = []
    for new_id, old_id in enumerate(order):
        g = groups[old_id]
        new.append({"id": new_id, "nodes": list(g["nodes"]),
                    "sinks": list(g["sinks"])})
    return new


class _Model:
    def __init__(self, eir, groups, profile=False, inline=True,
                 dirty_regs=False, policy="cost", cse_max_ops=0,
                 settle_words=_WORDS_PER_FUNC, activation="maskor",
                 pass_profile=False, lazy_pre=True, dispatch="chain",
                 commit_changed=True, threads=1, partition="auto",
                 absorb="defer", field_cache="off", field_cache_max=32,
                 field_cache_subset="all"):
        self.eir = eir
        self.profile = profile
        self.profile_mt = "none"
        self.pass_profile = pass_profile
        self.lazy_pre = lazy_pre
        self.dispatch = dispatch
        self.commit_changed = commit_changed
        self.field_cache = field_cache
        self.field_cache_max = field_cache_max
        self.field_cache_subset = field_cache_subset
        self.inline_enabled = inline
        self.dirty_regs = dirty_regs
        self.policy = policy
        self.cse_max_ops = cse_max_ops
        self.settle_words = settle_words
        self.activation = activation
        self.groups = groups
        self.n_groups = len(groups)
        self.n_words = max(1, (self.n_groups + _ACTIVE_WIDTH - 1) //
                           _ACTIVE_WIDTH)
        self.threads = int(threads)
        self.partition = partition
        self.absorb = absorb
        self.mt = self.threads > 1
        if self.mt and profile:
            raise ValueError("--profile requires --threads 1")
        self.unsupported = []

        self._index_vars()
        self._index_groups()
        self._index_consumers()
        self._validate_group_order()
        self._choose_inline()
        if self.mt:
            self._assign_partition()
        self._index_fields()
        self._index_regs()
        self._index_mems()
        self._index_sinks()
        self._index_ports()
        self._index_activation()
        self._index_reg_act()
        self._compute_stats()

    def _index_vars(self):
        eir = self.eir
        widths = [64]
        for v in eir.vars:
            widths.append(int(v["width"]))
        self.classes = sorted({0} | {clsv(w) for w in widths})
        used = set()
        self.input_name = {}
        for v in eir.vars:
            if v["kind"] == "input":
                self.input_name[v["id"]] = sanitize(v["name"], used)
        self.mem_name = {}
        for v in eir.vars:
            if v["kind"] == "mem":
                self.mem_name[v["id"]] = sanitize(v["name"], used)
        self.output_name = {}
        for vid in eir.outputs:
            v = eir.var(vid)
            if v["kind"] != "input":
                self.output_name[vid] = sanitize(v["name"], used)
        self.input_cls = {v["id"]: clsv(int(v["width"]))
                          for v in eir.vars if v["kind"] == "input"}

        for n in eir.nodes:
            if n["kind"] not in ("input", "reg", "comb", "mem_read"):
                self.unsupported.append("node %d kind %r" % (n["id"],
                                                             n["kind"]))
        for s in eir.sinks:
            if s["kind"] == "unsupported":
                self.unsupported.append(s.get("reason") or "unsupported sink")

    def _index_groups(self):
        eir = self.eir
        self.group_of_node = {n["id"]: -1 for n in eir.nodes}
        self.group_of_sink = {i: -1 for i in range(len(eir.sinks))}
        for g in self.groups:
            for nid in g["nodes"]:
                if nid not in self.group_of_node:
                    raise ValueError("group references unknown node %d" % nid)
                self.group_of_node[nid] = g["id"]
            for sid in g["sinks"]:
                if sid < 0 or sid >= len(eir.sinks):
                    raise ValueError("group references unknown sink %d" % sid)
                self.group_of_sink[sid] = g["id"]
        for n in eir.nodes:
            if n["kind"] == "input":
                continue
            if self.group_of_node[n["id"]] < 0:
                raise ValueError("node %d (%s) is not in any group"
                                 % (n["id"], n["kind"]))
        for i in range(len(eir.sinks)):
            if self.group_of_sink[i] < 0:
                raise ValueError("sink %d is not in any group" % i)
        self.group_nodes = [sorted(g["nodes"]) for g in self.groups]
        self.group_sinks = [list(g["sinks"]) for g in self.groups]
        for g in self.groups:
            for nid in g["nodes"]:
                n = eir.node(nid)
                if n["kind"] == "input":
                    raise ValueError("input node %d listed as group member" % nid)

    def _consumer_add(self, prod, kind, cid):
        self.consumers.setdefault(prod, []).append((kind, cid))
        self.refcount[prod] = self.refcount.get(prod, 0) + 1

    def _index_consumers(self):
        eir = self.eir
        self.consumers = {}
        self.refcount = {}
        for n in eir.nodes:
            if n["kind"] == "input":
                continue
            if n.get("expr") is None:
                continue
            for ref in eir.refs(n["expr"]):
                self._consumer_add(ref, "node", n["id"])
        for sid, s in enumerate(eir.sinks):
            for key in self._sink_trees(s):
                for ref in eir.refs(key):
                    self._consumer_add(ref, "sink", sid)

    def _validate_group_order(self):
        eir = self.eir
        for n in eir.nodes:
            if n["kind"] == "input" or n.get("expr") is None:
                continue
            pg = self.group_of_node[n["id"]]
            for ref in eir.refs(n["expr"]):
                rn = eir.node(ref)
                if rn["kind"] in ("comb", "mem_read"):
                    rg = self.group_of_node[ref]
                    if rg > pg or (rg == pg and ref >= n["id"]):
                        raise ValueError(
                            "group order violation: node %d group %d -> node "
                            "%d group %d" % (ref, rg, n["id"], pg))
        for sid, s in enumerate(eir.sinks):
            sg = self.group_of_sink[sid]
            for t in self._sink_trees(s):
                if t is None:
                    continue
                for ref in eir.refs(t):
                    rn = eir.node(ref)
                    if rn["kind"] in ("comb", "mem_read"):
                        rg = self.group_of_node[ref]
                        if rg > sg:
                            raise ValueError(
                                "group order violation: node %d group %d -> "
                                "sink %d group %d" % (ref, rg, sid, sg))

    def _sink_trees(self, s):
        kind = s["kind"]
        if kind == "mem_write":
            return [s.get("addr"), s.get("data"), s.get("enable")]
        if kind in ("fwrite", "display"):
            out = list(s.get("args", []))
            if s.get("enable") is not None:
                out.append(s["enable"])
            return out
        return []

    def _consumer_group(self, kind, cid):
        if kind == "node":
            return self.group_of_node[cid]
        return self.group_of_sink[cid]

    def _choose_inline(self):
        eir = self.eir
        self.node_cls = {n["id"]: clsv(int(n["width"])) for n in eir.nodes}
        self.field = {}
        top_driver = set()
        for vid in eir.outputs:
            for n in eir.nodes:
                if n.get("var") == vid and n["kind"] in ("comb", "mem_read"):
                    top_driver.add(n["id"])
        self.top_driver = top_driver

        for n in eir.nodes:
            nid = n["id"]
            kind = n["kind"]
            if kind == "input":
                self.field[nid] = True
                continue
            if kind == "reg":
                self.field[nid] = True
                continue
            gid = self.group_of_node[nid]
            ext = False
            for ckind, cid in self.consumers.get(nid, []):
                if self._consumer_group(ckind, cid) != gid:
                    ext = True
                    break
            self.field[nid] = ext or (nid in top_driver)

        self.inlined = {}
        self.expand_weight = {}
        for n in eir.nodes:
            nid = n["id"]
            kind = n["kind"]
            cand = (self.inline_enabled and kind == "comb"
                    and not self.field[nid]
                    and self.refcount.get(nid, 0) == 1
                    and nid not in top_driver)
            weight = self._expr_weight(n["expr"]) if n.get("expr") is not None \
                else 0
            self.expand_weight[nid] = weight
            if cand and weight <= _MAX_INLINE_OPS:
                self.inlined[nid] = True
            else:
                self.inlined[nid] = False
        self.profile_ops = {}
        for n in eir.nodes:
            nid = n["id"]
            expr = n.get("expr")
            self.profile_ops[nid] = (self._profile_weight(expr)
                                     if expr is not None else 0)

    def _expr_weight(self, t):
        if "node" in t:
            nid = t["node"]
            if self.inlined.get(nid):
                return self.expand_weight.get(nid, 1)
            return 1
        if "const" in t:
            return 0
        total = 1
        for a in t.get("args", []):
            total += self._expr_weight(a)
        return total

    def _profile_weight(self, t):
        if "node" in t:
            nid = t["node"]
            if self.inlined.get(nid):
                return self.profile_ops.get(nid, 0)
            return 0
        if "const" in t:
            return 0
        total = 1
        for a in t.get("args", []):
            total += self._profile_weight(a)
        return total

    def _index_fields(self):
        counts = {}
        acounts = {}
        self.field_idx = {}
        self.field_aidx = {}
        for n in self.eir.nodes:
            nid = n["id"]
            if n["kind"] in ("input", "reg"):
                continue
            if self.field.get(nid):
                c = self.node_cls[nid]
                if self.mt and self.field_atomic.get(nid, False):
                    idx = acounts.get(c, 0)
                    acounts[c] = idx + 1
                    self.field_aidx[nid] = (c, idx)
                else:
                    idx = counts.get(c, 0)
                    counts[c] = idx + 1
                    self.field_idx[nid] = (c, idx)
        self.n_fields = counts
        self.n_fields_a = acounts if self.mt else {}

    def _partition_auto(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))),
            "bench", "mt", "partitions.json")
        if os.path.isfile(path):
            obj = _load_json(path)
            if int(obj.get("n_groups", -1)) == self.n_groups:
                tab = obj.get("default", obj.get("active_bal", {}))
                key = str(self.threads)
                if key in tab:
                    sub = tab[key]
                    if isinstance(sub, dict):
                        if "owner" in sub:
                            return [int(x) for x in sub["owner"]]
                        return self._ranges_owner(sub["ranges"])
                    return self._ranges_owner(sub)
        return self._partition_blockcyclic(32)

    def _partition_blockcyclic(self, k):
        owner = []
        run = 0
        while len(owner) < self.n_groups:
            q = run % self.threads
            for _ in range(min(k, self.n_groups - len(owner))):
                owner.append(q)
            run += 1
        return owner

    def _ranges_owner(self, ranges):
        if len(ranges) != self.threads:
            raise ValueError("partition has %d ranges for %d threads"
                             % (len(ranges), self.threads))
        owner = [0] * self.n_groups
        expect = 0
        for q, r in enumerate(ranges):
            lo, hi = int(r[0]), int(r[1])
            if lo != expect or hi < lo or hi > self.n_groups:
                raise ValueError("partition ranges must cover groups in order")
            for gid in range(lo, hi):
                owner[gid] = q
            expect = hi
        if expect != self.n_groups:
            raise ValueError("partition ranges do not cover all groups")
        return owner

    def _partition_file_default(self, tab):
        key = str(self.threads)
        if key not in tab:
            raise ValueError("partition table has no entry for T=%d"
                             % self.threads)
        sub = tab[key]
        if isinstance(sub, dict):
            if "owner" in sub:
                return [int(x) for x in sub["owner"]]
            return self._ranges_owner(sub["ranges"])
        return self._ranges_owner(sub)

    def _partition_named(self, name):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))),
            "bench", "mt", "partitions.json")
        obj = _load_json(path)
        if int(obj.get("n_groups", -1)) != self.n_groups:
            if name == "blockcyclic":
                return self._partition_blockcyclic(32)
            raise ValueError("partition table is for %s groups, not %d"
                             % (obj.get("n_groups"), self.n_groups))
        return self._partition_file_default(obj[name])

    def _assign_partition(self):
        spec = self.partition
        if spec == "auto":
            owner = self._partition_auto()
        elif spec in ("active_bal", "blockcyclic"):
            owner = self._partition_named(spec)
        else:
            obj = _load_json(spec)
            if isinstance(obj, list):
                owner = [int(x) for x in obj]
            elif isinstance(obj, dict) and "owner" in obj:
                owner = [int(x) for x in obj["owner"]]
            elif isinstance(obj, dict) and "ranges" in obj:
                owner = self._ranges_owner(obj["ranges"])
            elif isinstance(obj, dict) and str(self.threads) in obj:
                owner = self._partition_file_default(obj)
            else:
                raise ValueError("unrecognised partition file: %s" % spec)
            if len(owner) != self.n_groups:
                raise ValueError("partition owner length %d != %d groups"
                                 % (len(owner), self.n_groups))
            if any(x < 0 or x >= self.threads for x in owner):
                raise ValueError("partition owner value out of range")
        self.owner = owner
        self.slice_groups = [[] for _ in range(self.threads)]
        for gid in range(self.n_groups):
            self.slice_groups[self.owner[gid]].append(gid)
        self.slice_runs = []
        for q in range(self.threads):
            gs = self.slice_groups[q]
            if not gs:
                raise ValueError("partition slice %d has no groups" % q)
            runs = []
            lo = gs[0]
            prev = gs[0]
            for gid in gs[1:]:
                if gid != prev + 1:
                    runs.append([lo, prev + 1])
                    lo = gid
                prev = gid
            runs.append([lo, prev + 1])
            self.slice_runs.append(runs)
        self.slice_ranges = self.slice_runs
        self.slice_words = []
        for q in range(self.threads):
            words = sorted({gid // _ACTIVE_WIDTH
                            for gid in self.slice_groups[q]})
            self.slice_words.append(words)
        self.inbox_live = [[False] * self.threads
                           for _ in range(self.threads)]
        self.inbox_words = [[set() for _ in range(self.threads)]
                            for _ in range(self.threads)]
        self.field_atomic = {}
        self.cross_fields = []
        self.cross_pairs = 0
        for n in self.eir.nodes:
            nid = n["id"]
            if not self.field.get(nid) or n["kind"] in ("input", "reg"):
                continue
            wg = self.group_of_node[nid]
            wo = self.owner[wg]
            atomic = False
            for ckind, cid in self.consumers.get(nid, []):
                cg = self._consumer_group(ckind, cid)
                co = self.owner[cg]
                if co != wo:
                    atomic = True
                    self.cross_pairs += 1
                    self.inbox_live[wo][co] = True
                    self.inbox_words[wo][co].add(cg // _ACTIVE_WIDTH)
            self.field_atomic[nid] = atomic
            if atomic:
                self.cross_fields.append(nid)
        self.poll_lists = []
        for q in range(self.threads):
            items = []
            for w in self.slice_words[q]:
                ps = [p for p in range(self.threads)
                      if w in self.inbox_words[p][q]]
                items.append((w, ps))
            self.poll_lists.append(items)
        self.n_inbox = (self.n_words + 7) // 8
        self.n_inbox_pad = ((self.n_inbox + 7) // 8) * 8
        self.n_words_pad = ((self.n_words + 7) // 8) * 8
        self.n_pending = (self.n_groups + 63) // 64
        self.n_pending_pad = ((self.n_pending + 7) // 8) * 8


    def _index_regs(self):
        eir = self.eir
        self.reg_nodes = []
        self.reg_slot = {}
        counts = {}
        for n in eir.nodes:
            if n["kind"] != "reg":
                continue
            vid = n["var"]
            c = clsv(int(eir.var(vid)["width"]))
            idx = counts.get(c, 0)
            counts[c] = idx + 1
            self.reg_nodes.append(n["id"])
            self.reg_slot[n["id"]] = (vid, c, idx)
        self.n_regs = counts
        self.reg_index = {nid: i for i, nid in enumerate(self.reg_nodes)}

    def _index_mems(self):
        eir = self.eir
        self.mem_vars = [v for v in eir.vars if v["kind"] == "mem"]
        self.mem_cls = {v["id"]: clsv(int(v["width"])) for v in self.mem_vars}

    def _index_sinks(self):
        eir = self.eir
        self.mem_writes = []
        self.side_sinks = []
        for sid, s in enumerate(eir.sinks):
            if s["kind"] == "mem_write":
                self.mem_writes.append(sid)
            elif s["kind"] in ("fwrite", "display"):
                self.side_sinks.append(sid)
            elif s["kind"] == "finish":
                pass
            elif s["kind"] == "unsupported":
                pass
            else:
                self.unsupported.append("sink %d kind %r" % (sid, s["kind"]))
        self.mem_write_index = {sid: i for i, sid in enumerate(self.mem_writes)}
        self.side_index = {sid: i for i, sid in enumerate(self.side_sinks)}
        self.mw_data_cls = {}
        for sid in self.mem_writes:
            s = eir.sinks[sid]
            self.mw_data_cls[sid] = self.mem_cls[s["mem"]]

    def _index_ports(self):
        eir = self.eir
        self.ports = []
        for vid in eir.outputs:
            v = eir.var(vid)
            if v["kind"] == "input":
                self.ports.append((v, "input"))
            elif v["kind"] == "reg":
                self.ports.append((v, "reg"))
            elif v["kind"] in ("output", "wire"):
                self.ports.append((v, "output"))
        self.driver_node = {}
        for n in eir.nodes:
            if n.get("var") is not None and n["kind"] in ("comb", "mem_read"):
                self.driver_node[n["var"]] = n["id"]
        lanes = 1
        for v, _k in self.ports:
            lanes = max(lanes, (int(v["width"]) + 63) // 64)
        self.max_lanes = lanes

    def _index_activation(self):
        eir = self.eir
        self.input_readers = {}
        self.reg_readers = {}
        self.node_ext = {}
        self.mem_read_groups = {}
        for n in eir.nodes:
            if n["kind"] != "input" and n.get("expr") is not None:
                gid = self.group_of_node[n["id"]]
                for ref in eir.refs(n["expr"]):
                    rn = eir.node(ref)
                    if rn["kind"] == "input":
                        self.input_readers.setdefault(rn["var"], set()).add(gid)
                    elif rn["kind"] == "reg":
                        self.reg_readers.setdefault(ref, set()).add(gid)
        for sid, s in enumerate(eir.sinks):
            gid = self.group_of_sink[sid]
            for t in self._sink_trees(s):
                if t is None:
                    continue
                for ref in eir.refs(t):
                    rn = eir.node(ref)
                    if rn["kind"] == "input":
                        self.input_readers.setdefault(rn["var"], set()).add(gid)
                    elif rn["kind"] == "reg":
                        self.reg_readers.setdefault(ref, set()).add(gid)
        for n in eir.nodes:
            nid = n["id"]
            if not self.field.get(nid) or n["kind"] in ("input", "reg"):
                continue
            gid = self.group_of_node[nid]
            others = set()
            for ckind, cid in self.consumers.get(nid, []):
                cg = self._consumer_group(ckind, cid)
                if cg != gid:
                    others.add(cg)
            self.node_ext[nid] = sorted(others)
        for n in eir.nodes:
            if n["kind"] == "mem_read":
                self.mem_read_groups.setdefault(n["mem"], set()).add(
                    self.group_of_node[n["id"]])

    def _index_reg_act(self):
        self.reg_act = {}
        for nid in self.reg_nodes:
            _vid, c, idx = self.reg_slot[nid]
            words = {}
            for tg in self.reg_readers.get(nid, []):
                tw = tg // _ACTIVE_WIDTH
                if self.mt:
                    key = (self.owner[tg], tw)
                else:
                    key = tw
                words[key] = words.get(key, 0) | (1 << (tg % _ACTIVE_WIDTH))
            if self.mt:
                enc = [((q << 16) | (tw << 8) | mask)
                       for (q, tw), mask in sorted(words.items())]
            else:
                enc = [(tw << 8) | mask for tw, mask in sorted(words.items())]
            self.reg_act[nid] = enc

    def _compute_stats(self):
        eir = self.eir
        cross = 0
        cross_state = 0
        for n in eir.nodes:
            if n["kind"] in ("input",):
                continue
            if n.get("expr") is None:
                continue
            pg = self.group_of_node[n["id"]]
            for ref in eir.refs(n["expr"]):
                rn = eir.node(ref)
                if rn["kind"] in ("comb", "mem_read"):
                    if self.group_of_node[ref] != pg:
                        cross += 1
                elif rn["kind"] in ("input", "reg"):
                    rg = -1 if rn["kind"] == "input" else self.group_of_node[ref]
                    if rg != pg:
                        cross_state += 1
        for sid, s in enumerate(eir.sinks):
            sg = self.group_of_sink[sid]
            for t in self._sink_trees(s):
                if t is None:
                    continue
                for ref in eir.refs(t):
                    rn = eir.node(ref)
                    if rn["kind"] in ("comb", "mem_read"):
                        if self.group_of_node[ref] != sg:
                            cross += 1
                    elif rn["kind"] in ("input", "reg"):
                        rg = -1 if rn["kind"] == "input" else \
                            self.group_of_node[ref]
                        if rg != sg:
                            cross_state += 1

        n_inlined = sum(1 for n in eir.nodes if self.inlined.get(n["id"]))
        n_fields = sum(self.n_fields.values())
        self.stats = dict(eir.stats)
        self.stats.update({
            "groups": self.n_groups,
            "active_words": self.n_words,
            "active_word_bits": _ACTIVE_WIDTH,
            "M": len(eir.nodes) + len(eir.sinks),
            "M_comb": sum(1 for n in eir.nodes
                          if n["kind"] in ("comb", "mem_read")),
            "M_state": sum(1 for n in eir.nodes
                           if n["kind"] in ("input", "reg")),
            "R": len(self.reg_nodes),
            "M_sink": len(eir.sinks),
            "n_inlined": n_inlined,
            "n_fields": n_fields,
            "C": cross,
            "C_state": cross_state,
        })
        if self.mt:
            cls_count = {}
            for nid in self.cross_fields:
                c = self.node_cls[nid]
                cls_count[str(c)] = cls_count.get(str(c), 0) + 1
            self.stats["mt"] = {
                "threads": self.threads,
                "absorb": self.absorb,
                "ranges": self.slice_ranges,
                "owner": self.owner,
                "poll": [[[w, ps] for (w, ps) in items]
                         for items in self.poll_lists],
                "slice_static_ops": [
                    sum(self.group_ops(gid) for gid in gs)
                    for gs in self.slice_groups],
                "slice_groups": [len(gs) for gs in self.slice_groups],
                "cross_fields": len(self.cross_fields),
                "cross_pairs": self.cross_pairs,
                "cross_field_classes": cls_count,
                "inbox_live": self.inbox_live,
                "n_inbox_words": self.n_inbox,
                "n_inbox_pad": self.n_inbox_pad,
                "n_pending_words": self.n_pending,
                "n_pending_pad": self.n_pending_pad,
                "pending_bytes": 2 * self.threads * self.threads *
                self.n_pending_pad * 8,
            }

    def group_of(self, kind, ident):
        if kind == "node":
            return self.group_of_node[ident]
        return self.group_of_sink[ident]

    def _weight_of_tree(self, t):
        return self._expr_weight(t)

    def node_emit_weight(self, nid):
        if self.inlined.get(nid):
            return 0
        n = self.eir.node(nid)
        if n["kind"] == "input":
            return 0
        return self.profile_ops.get(nid, 0)

    def sink_emit_weight(self, sid):
        total = 0
        for t in self._sink_trees(self.eir.sinks[sid]):
            if t is not None:
                total += self._profile_weight(t)
        return total

    def group_ops(self, gid):
        total = 0
        for nid in self.group_nodes[gid]:
            if self.inlined.get(nid):
                continue
            total += self.node_emit_weight(nid)
        for sid in self.group_sinks[gid]:
            total += self.sink_emit_weight(sid)
        return total


class _CseCtx:
    __slots__ = ("cand", "hoisted", "pre", "counter", "saved")

    def __init__(self, cand):
        self.cand = cand
        self.hoisted = {}
        self.pre = []
        self.counter = 0
        self.saved = 0


class _Emitter:
    def __init__(self, model):
        self.m = model
        self.eir = model.eir
        self.helpers = self._load_helpers()
        self._key_cache = {}
        self._size_cache = {}
        self._group_cand = {}
        self.cse_locals = 0
        self.cse_saved = 0
        self._field_cache = {}
        self.mt_q = 0

    def _load_helpers(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "rt", "helpers.inc")
        with open(path, "r") as f:
            return f.read().rstrip("\n")

    def _cse_key(self, t):
        key = self._key_cache.get(id(t))
        if key is not None:
            return key
        if "node" in t:
            key = ("n", t["node"])
        elif "const" in t:
            key = ("k", _const_value(t["const"]), int(t["width"]),
                   bool(t.get("signed", False)))
        else:
            args = tuple(self._cse_key(a) for a in t.get("args", []))
            key = ("o", t["op"], int(t["width"]),
                   bool(t.get("signed", False)), int(t.get("lsb", 0)),
                   int(t.get("count", 1)), args)
        self._key_cache[id(t)] = key
        return key

    def _cse_size(self, t):
        size = self._size_cache.get(id(t))
        if size is not None:
            return size
        if "node" in t or "const" in t:
            size = 0
        else:
            size = 1
            for a in t.get("args", []):
                size += self._cse_size(a)
        self._size_cache[id(t)] = size
        return size

    def _group_candidates(self, gid):
        cached = self._group_cand.get(gid)
        if cached is not None:
            return cached
        m = self.m
        limit = m.cse_max_ops
        if limit == 0:
            self._group_cand[gid] = {}
            return {}
        roots = []
        for nid in m.group_nodes[gid]:
            if m.inlined.get(nid):
                continue
            expr = m.eir.node(nid).get("expr")
            if expr is not None:
                roots.append(expr)
        for sid in m.group_sinks[gid]:
            for t in m._sink_trees(m.eir.sinks[sid]):
                if t is not None:
                    roots.append(t)
        counts = {}
        uncond = {}
        sizes = {}

        def walk(t, cond):
            if "node" in t:
                nid = t["node"]
                if m.inlined.get(nid):
                    walk(m.eir.node(nid)["expr"], cond)
                return
            if "const" in t:
                return
            key = self._cse_key(t)
            counts[key] = counts.get(key, 0) + 1
            if not cond:
                uncond[key] = uncond.get(key, 0) + 1
            size = self._cse_size(t)
            sizes[key] = size
            is_mux = t["op"] == "mux"
            for i, a in enumerate(t.get("args", [])):
                walk(a, cond or (is_mux and i >= 1))

        for root in roots:
            walk(root, False)
        cand = {}
        for key, count in counts.items():
            if count < 2 or uncond.get(key, 0) < 1:
                continue
            size = sizes.get(key, 0)
            if size < 2:
                continue
            if limit > 0 and size > limit:
                continue
            cand[key] = (count, size)
        self._group_cand[gid] = cand
        return cand

    def _cvt(self, expr, frm, to):
        if frm == to:
            return expr
        if to == 0:
            return "gs_to_u64(%s)" % expr
        if to == 1:
            return "gs_to_u128(%s)" % expr
        if frm == 0:
            return "gs_w_from64<%d>(%s)" % (to, expr)
        if frm == 1:
            return "gs_w_from128<%d>(%s)" % (to, expr)
        return "gs_w_resize<%d>(%s)" % (to, expr)

    def _mask(self, expr, cls, width):
        if cls == 0:
            return _wrap(expr, width)
        if cls == 1:
            return "gs_m128((%s), %d)" % (expr, width)
        return "gs_w_mask((%s), %d)" % (expr, width)

    def _finish(self, expr, dcls, ccls, width):
        return self._cvt(self._mask(expr, dcls, width), dcls, ccls)

    def _truth(self, expr, cls):
        if cls >= 2:
            return "gs_w_nonzero(%s)" % expr
        return "((%s) != 0)" % expr

    def _field_is_atomic(self, nid):
        return self.m.mt and self.m.field_atomic.get(nid, False)

    def _field_read(self, nid):
        m = self.m
        if self._field_is_atomic(nid):
            c, idx = m.field_aidx[nid]
            return "%s[%d].load(std::memory_order_relaxed)" % (
                _arr_a_of(c), idx)
        c, idx = m.field_idx[nid]
        local = self._field_cache.get((c, idx))
        if local is not None:
            return local
        return "%s[%d]" % (_arr_of(c), idx)

    def _field_write(self, nid, val):
        m = self.m
        if self._field_is_atomic(nid):
            c, idx = m.field_aidx[nid]
            return "%s[%d].store(%s, std::memory_order_relaxed)" % (
                _arr_a_of(c), idx, val)
        c, idx = m.field_idx[nid]
        return "%s[%d] = %s" % (_arr_of(c), idx, val)

    def _field_ref(self, nid):
        m = self.m
        if self._field_is_atomic(nid):
            c, idx = m.field_aidx[nid]
            return _arr_a_of(c), idx
        c, idx = m.field_idx[nid]
        return _arr_of(c), idx

    def _read_node(self, nid, ctx=None, cond=False):
        m = self.m
        n = self.eir.node(nid)
        if n["kind"] == "input":
            vid = n["var"]
            return "in_%s" % m.input_name[vid]
        if n["kind"] == "reg":
            _vid, c, idx = m.reg_slot[nid]
            return "reg%d_[%d]" % (c, idx)
        if m.inlined.get(nid):
            return self._compute(n["expr"], ctx, cond)
        if m.field.get(nid):
            return self._field_read(nid)
        return "l%d" % nid

    def _read_tree(self, t, ctx=None, cond=False):
        if "node" in t:
            return self._read_node(t["node"], ctx, cond)
        if "const" in t:
            cls = clsv(int(t["width"]))
            return _lit(_const_value(t["const"]), int(t["width"]), cls)
        return self._compute(t, ctx, cond)

    def _compute(self, t, ctx=None, cond=False):
        if "node" in t or "const" in t:
            return self._read_tree(t, ctx, cond)
        if ctx is not None:
            key = self._cse_key(t)
            name = ctx.hoisted.get(key)
            if name is not None:
                ctx.saved += ctx.cand[key][1]
                return name
            if not cond and key in ctx.cand:
                expr = self._compute_impl(t, ctx, cond)
                name = "cse%d" % ctx.counter
                ctx.counter += 1
                cls = clsv(int(t["width"]))
                ctx.pre.append("%s %s = %s;" % (_type_of(cls), name, expr))
                ctx.hoisted[key] = name
                self.cse_locals += 1
                return name
        return self._compute_impl(t, ctx, cond)

    def _compute_impl(self, t, ctx=None, cond=False):
        eir = self.eir
        if "node" in t or "const" in t:
            return self._read_tree(t, ctx, cond)
        width = int(t["width"])
        name = t["op"]
        signed = bool(t.get("signed", False))
        args = t.get("args", [])
        ccls = clsv(width)
        argw = [eir.tree_width(a) for a in args]
        argc = [clsv(w) for w in argw]
        dcls = max([ccls] + argc) if argc else ccls

        def arg(i):
            return self._cvt(self._read_tree(args[i], ctx, cond),
                             argc[i], dcls)

        def finish(expr):
            return self._finish(expr, dcls, ccls, width)

        def truth(expr, cls):
            return self._truth(expr, cls)

        if name == "not":
            if dcls == 0:
                return _wrap("~(%s)" % arg(0), width)
            if dcls == 1:
                return finish("~(%s)" % arg(0))
            return finish("gs_w_not(%s)" % arg(0))
        if name == "neg":
            if dcls == 0:
                return _wrap("(0ULL - (%s))" % arg(0), width)
            if dcls == 1:
                return finish("((gs_u128)0 - (%s))" % arg(0))
            return finish("gs_w_neg(%s)" % arg(0))
        if name in ("and", "or", "xor", "add", "sub", "mul"):
            opstr = {"and": "&", "or": "|", "xor": "^",
                     "add": "+", "sub": "-", "mul": "*"}[name]
            if dcls == 0:
                return _wrap("((%s) %s (%s))" % (arg(0), opstr, arg(1)), width)
            if dcls == 1:
                return finish("((%s) %s (%s))" % (arg(0), opstr, arg(1)))
            return finish("gs_w_%s(%s, %s)" % (name, arg(0), arg(1)))
        if name in ("div", "mod"):
            if dcls == 0:
                if signed:
                    fn = "gs_sdiv" if name == "div" else "gs_smod"
                    return "%s((%s), (%s), %d)" % (fn, arg(0), arg(1), width)
                opstr = "/" if name == "div" else "%"
                return _wrap("(((%s) == 0) ? 0ULL : ((%s) %s (%s)))"
                             % (arg(1), arg(0), opstr, arg(1)), width)
            if dcls == 1:
                if signed:
                    fn = "gs_sdiv128" if name == "div" else "gs_smod128"
                else:
                    fn = "gs_udiv128" if name == "div" else "gs_umod128"
                return finish("%s((%s), (%s), %d)" % (fn, arg(0), arg(1),
                                                      width))
            fn = ("gs_w_sdiv" if signed else "gs_w_udiv") if name == "div" \
                else ("gs_w_smod" if signed else "gs_w_umod")
            return finish("%s((%s), (%s), %d)" % (fn, arg(0), arg(1), width))
        if name in ("shl", "shr"):
            if dcls == 0:
                opstr = "<<" if name == "shl" else ">>"
                if argw[0] <= 0:
                    return "0ULL"
                return _wrap("(((%s) >= %d) ? 0ULL : ((%s) %s (%s)))"
                             % (arg(1), argw[0], arg(0), opstr, arg(1)), width)
            if dcls == 1:
                fn = "gs_shl128" if name == "shl" else "gs_shr128"
                return finish("(((%s) >= %d) ? (gs_u128)0 : %s((%s), (%s), %d))"
                              % (arg(1), argw[0], fn, arg(0), arg(1), width))
            fn = "gs_w_shl" if name == "shl" else "gs_w_shr"
            return finish("((gs_w_shift_count(%s) >= (uint64_t)%d) ? "
                          "gs_w_zero<%d>() : %s((%s), (%s), %d))"
                          % (arg(1), argw[0], dcls, fn, arg(0), arg(1), width))
        if name == "sar":
            if dcls == 0:
                return _wrap("gs_sar((%s), (%s), %d)"
                             % (arg(0), arg(1), argw[0]), width)
            if dcls == 1:
                return finish("gs_sar128((%s), (%s), %d)"
                              % (arg(0), arg(1), argw[0]))
            return finish("gs_w_sar((%s), (%s), %d)"
                          % (arg(0), arg(1), argw[0]))
        if name in ("eq", "ne"):
            if dcls >= 2:
                cmp = "gs_w_cmp_u(%s, %s)" % (arg(0), arg(1))
                return "((uint64_t)(%s %s 0))" % (
                    cmp, "==" if name == "eq" else "!=")
            opstr = "==" if name == "eq" else "!="
            return "((uint64_t)(((%s) %s (%s)) ? 1ULL : 0ULL))" % (
                arg(0), opstr, arg(1))
        if name in ("lt", "le", "gt", "ge"):
            opstr = {"lt": "<", "le": "<=", "gt": ">",
                     "ge": ">="}[name]
            if dcls >= 2:
                if signed:
                    cmp = "gs_w_cmp_s(%s, %s, %d, %d)" % (
                        arg(0), arg(1), argw[0], argw[1])
                else:
                    cmp = "gs_w_cmp_u(%s, %s)" % (arg(0), arg(1))
                return "((uint64_t)((%s) %s 0 ? 1ULL : 0ULL))" % (cmp, opstr)
            if signed:
                if dcls == 0:
                    x = "gs_sext((%s), %d)" % (arg(0), argw[0])
                    y = "gs_sext((%s), %d)" % (arg(1), argw[1])
                else:
                    x = "gs_sext128((%s), %d)" % (arg(0), argw[0])
                    y = "gs_sext128((%s), %d)" % (arg(1), argw[1])
                return ("((uint64_t)(((int64_t)(%s) %s (int64_t)(%s)) ? "
                        "1ULL : 0ULL))" % (x, opstr, y))
            return "((uint64_t)(((%s) %s (%s)) ? 1ULL : 0ULL))" % (
                arg(0), opstr, arg(1))
        if name in ("logand", "logor"):
            if dcls >= 2:
                nz0 = "gs_w_nonzero(%s)" % arg(0)
                nz1 = "gs_w_nonzero(%s)" % arg(1)
            else:
                nz0 = "((%s) != 0)" % arg(0)
                nz1 = "((%s) != 0)" % arg(1)
            joiner = " && " if name == "logand" else " || "
            return "((uint64_t)((%s%s%s) ? 1ULL : 0ULL))" % (nz0, joiner, nz1)
        if name == "lognot":
            if dcls >= 2:
                return "((uint64_t)(gs_w_nonzero(%s) ? 0ULL : 1ULL))" % arg(0)
            return "((uint64_t)(((%s) == 0) ? 1ULL : 0ULL))" % arg(0)
        if name in ("redand", "redor", "redxor"):
            aw = argw[0]
            ac = argc[0]
            x = self._read_tree(args[0], ctx, cond)
            if ac >= 2:
                return "%s(%s, %d)" % ("gs_w_" + name, x, aw)
            if ac == 1:
                return "%s(%s, %d)" % ("gs_" + name + "128", x, aw)
            if name == "redand":
                return "((uint64_t)(((%s) == 0x%XULL) ? 1ULL : 0ULL))" % (
                    x, _mask_lit(aw))
            if name == "redor":
                return "((uint64_t)(((%s) != 0) ? 1ULL : 0ULL))" % x
            return "((uint64_t)(__builtin_popcountll(%s) & 1ULL))" % x
        if name == "mux":
            cond_expr = self._read_tree(args[0], ctx, cond)
            cond_cls = argc[0]
            dcls2 = max([ccls, argc[1], argc[2]])
            then = self._cvt(self._read_tree(args[1], ctx, True),
                             argc[1], dcls2)
            els = self._cvt(self._read_tree(args[2], ctx, True),
                            argc[2], dcls2)
            return self._finish("((%s) ? (%s) : (%s))"
                                % (truth(cond_expr, cond_cls), then, els),
                                dcls2, ccls, width)
        if name == "concat":
            vals = [self._read_tree(a, ctx, cond) for a in args]
            widths = [eir.tree_width(a) for a in args]
            total = sum(widths)
            offset = total
            terms = []
            for val, aw, ac in zip(vals, widths, argc):
                offset -= aw
                v = self._cvt(val, ac, ccls)
                if ccls == 0:
                    terms.append("(%s)" % v if offset == 0
                                 else "((%s) << %d)" % (v, offset))
                elif ccls == 1:
                    terms.append("gs_shl128_const(%s, %d, %d)"
                                 % (v, offset, total))
                else:
                    terms.append("gs_w_shl_const(%s, %d, %d)"
                                 % (v, offset, total))
            if len(terms) == 1:
                expr = terms[0]
            elif ccls >= 2:
                expr = terms[0]
                for term in terms[1:]:
                    expr = "gs_w_or(%s, %s)" % (expr, term)
            else:
                expr = " | ".join(terms)
            return self._finish(expr, ccls, ccls, width)
        if name == "slice":
            ac = argc[0]
            x = self._read_tree(args[0], ctx, cond)
            lsb = int(t.get("lsb", 0))
            if ac == 0:
                expr = "(0ULL)" if lsb >= 64 else "((%s) >> %d)" % (x, lsb)
            elif ac == 1:
                expr = "gs_shr128_const(%s, %d, 128)" % (x, lsb)
            else:
                expr = "gs_w_shr_const(%s, %d, %d)" % (x, lsb, argw[0])
            return self._cvt(self._mask(expr, ac, width), ac, ccls)
        if name == "sext":
            aw = argw[0]
            x = self._cvt(self._read_tree(args[0], ctx, cond), argc[0], ccls)
            if ccls == 0:
                return _wrap("gs_sext((%s), %d)" % (x, aw), width)
            if ccls == 1:
                return self._mask("gs_sext128((%s), %d)" % (x, aw), 1, width)
            return self._mask("gs_w_sext((%s), %d)" % (x, aw), ccls, width)
        if name == "zext":
            return self._mask(self._cvt(self._read_tree(args[0], ctx, cond),
                                        argc[0], ccls), ccls, width)
        if name == "replicate":
            aw = argw[0]
            x = self._read_tree(args[0], ctx, cond)
            ac = argc[0]
            val = self._cvt(x, ac, ccls)
            count = int(t.get("count", 1))
            total = aw * count
            terms = []
            for k in range(count):
                offset = (count - 1 - k) * aw
                if ccls == 0:
                    terms.append("(%s)" % val if offset == 0
                                 else "((%s) << %d)" % (val, offset))
                elif ccls == 1:
                    terms.append("gs_shl128_const(%s, %d, %d)"
                                 % (val, offset, total))
                else:
                    terms.append("gs_w_shl_const(%s, %d, %d)"
                                 % (val, offset, total))
            if len(terms) == 1:
                expr = terms[0]
            elif ccls >= 2:
                expr = terms[0]
                for term in terms[1:]:
                    expr = "gs_w_or(%s, %s)" % (expr, term)
            else:
                expr = " | ".join(terms)
            return self._finish(expr, ccls, ccls, width)
        raise ValueError("unknown tree op %r" % name)

    def _activation_masks(self, gid, targets):
        cw = gid // _ACTIVE_WIDTH
        same = 0
        words = {}
        for tg in targets:
            tw = tg // _ACTIVE_WIDTH
            if tw == cw:
                same |= 1 << (tg % _ACTIVE_WIDTH)
            else:
                words[tw] = words.get(tw, 0) | (1 << (tg % _ACTIVE_WIDTH))
        return same, words

    def _mt_activation_masks(self, gid, targets):
        m = self.m
        q = self.mt_q
        cw = gid // _ACTIVE_WIDTH
        same = 0
        words = {}
        cross = {}
        for tg in targets:
            tw = tg // _ACTIVE_WIDTH
            bit = 1 << (tg % _ACTIVE_WIDTH)
            ow = m.owner[tg]
            if ow == q:
                if tw == cw:
                    same |= bit
                else:
                    words[tw] = words.get(tw, 0) | bit
            else:
                key = (ow, tg // 64)
                cross[key] = cross.get(key, 0) | (1 << (tg % 64))
        return same, words, cross

    def _activate_lines(self, gid, targets):
        same, words = self._activation_masks(gid, targets)
        out = []
        if same:
            out.append("f |= 0x%02X;" % same)
        for tw in sorted(words):
            out.append("active_[%d] |= 0x%02X;" % (tw, words[tw]))
        return out

    def _field_change_lines(self, nid, gid):
        m = self.m
        indent = "  "
        targets = m.node_ext.get(nid, [])
        if m.mt:
            q = self.mt_q
            same, words, cross = self._mt_activation_masks(gid, targets)
            out = ["%s%s _old = %s;"
                   % (indent, _type_of(m.node_cls[nid]),
                      self._field_read(nid)),
                   "%s%s;" % (indent, self._field_write(nid, "_n")),
                   "%suint64_t _t = (uint64_t)(_n != _old);" % indent]
            if same:
                out.append("%sf |= (uint8_t)(0x%02X & (0 - _t));"
                           % (indent, same))
            for tw in sorted(words):
                out.append("%smyact_[%d][%d] |= (uint8_t)(0x%02X & "
                           "(0 - _t));" % (indent, q, tw, words[tw]))
            if cross:
                out.append("%sif (_t) {" % indent)
                for (ow, wi) in sorted(cross):
                    out.append("%s  out_[%d][%d][%d] |= 0x%016XULL;"
                               % (indent, q, ow, wi, cross[(ow, wi)]))
                out.append("%s}" % indent)
            out.append("%s}" % indent)
            return out
        c, fi = m.field_idx[nid]
        arr = _arr_of(c)
        local = self._field_cache.get((c, fi))
        if m.activation == "branch":
            out = ["%sif (_n != %s[%d]) { %s[%d] = _n;"
                   % (indent, arr, fi, arr, fi)]
            for s in self._activate_lines(gid, targets):
                out.append(indent + "  " + s)
            out.append(indent + "} }")
            return out
        same, words = self._activation_masks(gid, targets)
        if local is not None:
            out = ["%s%s _old = %s;" % (indent, _type_of(c), local),
                   "%s%s = _n;" % (indent, local),
                   "%suint64_t _t = (uint64_t)(_n != _old);" % indent]
        else:
            out = ["%s%s _old = %s[%d];" % (indent, _type_of(c), arr, fi),
                   "%s%s[%d] = _n;" % (indent, arr, fi),
                   "%suint64_t _t = (uint64_t)(_n != _old);" % indent]
        if m.profile_mt != "none":
            out.append("%sif (_t) {" % indent)
            for tg in targets:
                out.append("%s  mt_edge(%d, %d);" % (indent, gid, tg))
            out.append("%s}" % indent)
        if same:
            out.append("%sf |= (uint8_t)(0x%02X & (0 - _t));" % (indent, same))
        if words and m.activation == "hybrid":
            out.append("%sif (_t) {" % indent)
            for tw in sorted(words):
                out.append("%s  active_[%d] |= 0x%02X;"
                           % (indent, tw, words[tw]))
            out.append("%s}" % indent)
        else:
            for tw in sorted(words):
                out.append("%sactive_[%d] |= (uint8_t)(0x%02X & (0 - _t));"
                           % (indent, tw, words[tw]))
        out.append("%s}" % indent)
        return out

    def _set_active_lines(self, targets):
        m = self.m
        if m.mt:
            words = {}
            for tg in targets:
                key = (m.owner[tg], tg // _ACTIVE_WIDTH)
                words[key] = words.get(key, 0) | (1 << (tg % _ACTIVE_WIDTH))
            return ["myact_[%d][%d] |= 0x%02X;" % (q, w, mask)
                    for (q, w), mask in sorted(words.items())]
        words = {}
        for tg in targets:
            tw = tg // _ACTIVE_WIDTH
            words[tw] = words.get(tw, 0) | (1 << (tg % _ACTIVE_WIDTH))
        return ["active_[%d] |= 0x%02X;" % (tw, words[tw])
                for tw in sorted(words)]

    def _mem_read_expr(self, n):
        m = self.m
        eir = self.eir
        mv = eir.var(n["mem"])
        mc = m.mem_cls[n["mem"]]
        depth = int(mv.get("array", {}).get("depth", 0)) if mv.get("array") \
            else 0
        addr = self._cvt(self._read_tree(n["expr"]), clsv(eir.tree_width(
            n["expr"])), 0)
        name = "mem_%s" % m.mem_name[n["mem"]]
        zero = _zero_of(mc)
        return addr, "((_a < %d) ? %s[_a] : %s)" % (depth, name, zero), mc, depth

    def _emit_node_assign(self, nid, lines, ctx=None):
        m = self.m
        n = self.eir.node(nid)
        if n["kind"] == "input":
            return
        if ctx is not None:
            ctx.pre = []
        if n["kind"] == "reg":
            vid, c, idx = m.reg_slot[nid]
            v = self.eir.var(vid)
            ac = clsv(self.eir.tree_width(n["expr"]))
            val = self._cvt(self._mask(self._read_tree(n["expr"], ctx),
                                       ac, int(v["width"])), ac, c)
            if ctx is not None:
                lines.extend(ctx.pre)
            if m.dirty_regs and m.commit_changed and not m.mt:
                lines.append("{ %s _n = %s; reg_next_buf%d_[%d] = _n; "
                             "if (_n != reg%d_[%d]) dr%d_[nd%d_++] = %d; }"
                             % (_type_of(c), val, c, idx, c, idx, c, c, idx))
            elif m.dirty_regs:
                lines.append("reg_next_buf%d_[%d] = %s;" % (c, idx, val))
                if m.mt:
                    q = self.mt_q
                    lines.append(
                        "if (!dp%d_[%d][%d]) { dp%d_[%d][%d] = 1; "
                        "dr%d_[%d][nd%d_[%d]++] = %d; }"
                        % (c, q, idx, c, q, idx, c, q, c, q, idx))
                else:
                    lines.append("if (!dp%d_[%d]) { dp%d_[%d] = 1; "
                                 "dr%d_[nd%d_++] = %d; }"
                                 % (c, idx, c, idx, c, c, idx))
            else:
                lines.append("reg_next_buf%d_[%d] = %s;" % (c, idx, val))
            return
        if n["kind"] == "mem_read":
            mv = self.eir.var(n["mem"])
            mc = m.mem_cls[n["mem"]]
            depth = int(mv.get("array", {}).get("depth", 0)) if mv.get("array") \
                else 0
            ac = clsv(self.eir.tree_width(n["expr"]))
            addr = self._cvt(self._read_tree(n["expr"], ctx), ac, 0)
            val = self._cvt(self._mask(
                "((_a < %d) ? mem_%s[_a] : %s)"
                % (depth, m.mem_name[n["mem"]], _zero_of(mc)),
                mc, int(n["width"])), mc, m.node_cls[nid])
            if ctx is not None:
                lines.extend(ctx.pre)
            if m.field.get(nid):
                lines.append("{ uint64_t _a = %s;" % addr)
                lines.append("  %s _n = %s;"
                             % (_type_of(m.node_cls[nid]), val))
                lines.extend(self._field_change_lines(
                    nid, m.group_of_node[nid]))
            else:
                lines.append("{ uint64_t _a = %s;" % addr)
                lines.append("  l%d = %s;" % (nid, val))
                lines.append("}")
            return
        if n["kind"] != "comb":
            return
        expr = self._compute(n["expr"], ctx)
        if ctx is not None:
            lines.extend(ctx.pre)
        if m.field.get(nid):
            lines.append("{ %s _n = %s;" % (_type_of(m.node_cls[nid]), expr))
            lines.extend(self._field_change_lines(
                nid, m.group_of_node[nid]))
        else:
            lines.append("l%d = %s;" % (nid, expr))

    def _emit_sink(self, sid, lines, ctx=None):
        m = self.m
        s = self.eir.sinks[sid]
        kind = s["kind"]
        if ctx is not None:
            ctx.pre = []
        if kind == "mem_write":
            wi = m.mem_write_index[sid]
            mc = m.mw_data_cls[sid]
            mv = self.eir.var(s["mem"])
            width = int(mv["width"])
            en_cls = clsv(self.eir.tree_width(s["enable"]))
            en = self._read_tree(s["enable"], ctx)
            addr = self._cvt(self._read_tree(s["addr"], ctx),
                             clsv(self.eir.tree_width(s["addr"])), 0)
            dc = clsv(self.eir.tree_width(s["data"]))
            data = self._cvt(self._mask(self._read_tree(s["data"], ctx),
                                        dc, width), dc, mc)
            if ctx is not None:
                lines.extend(ctx.pre)
            lines.append("mw_en_[%d] = %s ? 1 : 0;" %
                         (wi, self._truth(en, en_cls)))
            lines.append("if (mw_en_[%d]) {" % wi)
            lines.append("  mw_addr_[%d] = gs_to_u64(%s);" % (wi, addr))
            lines.append("  mw_data%d_[%d] = %s;" % (mc, wi, data))
            lines.append("}")
        elif kind in ("fwrite", "display"):
            si = m.side_index[sid]
            enable = s.get("enable")
            en = None
            if kind == "fwrite" and enable is not None:
                ec = clsv(self.eir.tree_width(enable))
                en = self._truth(self._read_tree(enable, ctx), ec)
            args = list(s.get("args", []))
            vals = ""
            widths = ""
            signs = ""
            if args:
                vals = ", ".join("gs_to_u64(%s)" % self._read_tree(a, ctx)
                                 for a in args)
                widths = ", ".join(str(self.eir.tree_width(a)) for a in args)
                signs = ", ".join("true" if self.eir.tree_signed(a) else "false"
                                  for a in args)
            if ctx is not None:
                lines.extend(ctx.pre)
            indent = ""
            if kind == "fwrite" and enable is not None:
                lines.append("side_en_[%d] = %s ? 1 : 0;" % (si, en))
                lines.append("if (side_en_[%d]) {" % si)
                indent = "  "
            else:
                lines.append("side_en_[%d] = 1;" % si)
            if not args:
                lines.append("%sside_buf_[%d] = gs_fmt(%s, nullptr, nullptr, "
                             "nullptr, 0);" % (indent, si,
                                               cxx_string(s.get("format", ""))))
            else:
                k = len(args)
                lines.append("%s{ uint64_t _fv[%d] = {%s}; int _fw[%d] = {%s}; "
                             "bool _fs[%d] = {%s};"
                             % (indent, k, vals, k, widths, k, signs))
                lines.append("%s  side_buf_[%d] = gs_fmt(%s, _fv, _fw, _fs, "
                             "%d); }" % (indent, si,
                                         cxx_string(s.get("format", "")), k))
            if kind == "fwrite" and enable is not None:
                lines.append("}")
        elif kind == "finish":
            lines.append("finished_ = true;")
        elif kind == "unsupported":
            pass
        else:
            raise ValueError("unknown sink kind %r" % kind)

    def _group_body(self, gid):
        m = self.m
        body = []
        for nid in m.group_nodes[gid]:
            if m.inlined.get(nid):
                continue
            if m.field.get(nid):
                continue
            n = self.eir.node(nid)
            if n["kind"] in ("comb", "mem_read"):
                body.append("%s l%d;" % (_type_of(m.node_cls[nid]), nid))
        cand = self._group_candidates(gid)
        ctx = _CseCtx(cand) if cand else None
        for nid in m.group_nodes[gid]:
            if m.inlined.get(nid):
                continue
            self._emit_node_assign(nid, body, ctx)
        for sid in m.group_sinks[gid]:
            self._emit_sink(sid, body, ctx)
        return body, ctx

    def _activation(self, targets):
        return self._set_active_lines(targets)

    def _header(self):
        m = self.m
        lines = []
        add = lines.append
        add("#pragma once")
        add("#include <cstdint>")
        add("#include <cstdio>")
        add("#include <cstring>")
        add("#include <cstdlib>")
        add("#include <string>")
        add("#include <vector>")
        add("#include <array>")
        if m.mt:
            add("#include <atomic>")
            add("#include <thread>")
        add("")
        add("using gs_u128 = unsigned __int128;")
        add("using gs_s128 = __int128;")
        add("static constexpr int GSIM_LANES = %d;" % m.max_lanes)
        add("template <int L> struct GsimWideT { uint64_t l[L]; };")
        add("")
        add("/// GSIM-style 2-state execution model. See docs/EIR.md.")
        add("class GsimModel {")
        add(" public:")
        add("  GsimModel();")
        if m.profile_mt != "none" or m.mt or m.pass_profile:
            add("  ~GsimModel();")
        add("  void step();")
        add("  uint64_t cycle() const;")
        add("  bool finished() const;")
        for v, kind in m.ports:
            cname = self._port_cname(v)
            if kind == "input":
                if int(v["width"]) <= 64:
                    add("  void set_%s(uint64_t v);" % cname)
                else:
                    add("  void set_%s(const std::array<uint64_t, "
                        "GSIM_LANES>& v);" % cname)
            if kind in ("input", "output", "reg"):
                add("  %s get_%s() const;" % (self._port_type(v), cname))
        if m.profile:
            add("  uint64_t profile_groups_checked() const;")
            add("  uint64_t profile_groups_active() const;")
            add("  uint64_t profile_ops_evaluated() const;")
        add("")
        add(" private:")
        if m.mt:
            add("  void mt_worker(int q);")
            add("  void mt_pin(int q);")
            add("  uint32_t mt_barrier(int q, uint32_t& sense, uint32_t add);")
            add("  void mt_settle(int q, uint32_t& sense);")
            add("  uint32_t mt_pass(int q);")
            add("  void mt_drain_one(int q, int p);")
            add("  void mt_poll_one(int q, int p, int w);")
            add("  void mt_poll_block(int q, int w);")
            for q in range(m.threads):
                add("  void mt_drain_%d(int buf);" % q)
                add("  uint32_t mt_slice_%d();" % q)
                add("  uint32_t mt_flush_%d(int buf);" % q)
                add("  void mt_clear_%d(int buf);" % q)
                for k in range(self._slice_n_chunks(q)):
                    add("  uint32_t settle_s%d_c%d();" % (q, k))
            add("  void commit();")
        else:
            add("  void settle();")
            add("  void commit();")
            for k in range(self._n_chunks()):
                add("  void settle_c%d();" % k)
            if m.pass_profile:
                add("  void settle_p(int _phase);")
                for k in range(self._n_chunks()):
                    add("  void settle_pc%d(int _phase);" % k)
        add("")
        if m.mt:
            for c in m.classes:
                add("  std::array<%s, %d> %s;"
                    % (_type_of(c), m.n_fields.get(c, 0), _arr_of(c)))
            for c in m.classes:
                if m.n_fields_a.get(c, 0):
                    add("  std::array<std::atomic<%s>, %d> %s;"
                        % (_type_of(c), m.n_fields_a[c], _arr_a_of(c)))
        else:
            for c in m.classes:
                add("  std::array<%s, %d> %s;"
                    % (_type_of(c), m.n_fields.get(c, 0), _arr_of(c)))
        for c in m.classes:
            add("  std::array<%s, %d> reg%d_;"
                % (_type_of(c), m.n_regs.get(c, 0), c))
            add("  std::array<%s, %d> reg_next_buf%d_;"
                % (_type_of(c), m.n_regs.get(c, 0), c))
        if m.mt:
            add("  alignas(64) uint8_t myact_[%d][%d];"
                % (m.threads, m.n_words_pad))
            add("  alignas(64) uint64_t out_[%d][%d][%d];"
                % (m.threads, m.threads, m.n_inbox_pad))
            add("  alignas(64) uint64_t pending_[2][%d][%d][%d];"
                % (m.threads, m.threads, m.n_pending_pad))
            add("  std::array<uint32_t, %d> pass_parity_;" % m.threads)
            add("  alignas(64) std::atomic<uint64_t> inbox_[%d][%d][%d];"
                % (m.threads, m.threads, m.n_inbox_pad))
        else:
            add("  std::array<uint8_t, %d> active_;" % m.n_words)
        for v in m.eir.vars:
            if v["kind"] == "input":
                add("  %s in_%s;" % (_type_of(m.input_cls[v["id"]]),
                                     m.input_name[v["id"]]))
        add("  std::array<uint64_t, %d> mw_en_;" % len(m.mem_writes))
        add("  std::array<uint64_t, %d> mw_addr_;" % len(m.mem_writes))
        for c in sorted(set(m.mw_data_cls.values())) if m.mw_data_cls else []:
            add("  std::array<%s, %d> mw_data%d_;"
                % (_type_of(c), len(m.mem_writes), c))
        add("  std::array<std::string, %d> side_buf_;" % len(m.side_sinks))
        add("  std::array<uint8_t, %d> side_en_;" % len(m.side_sinks))
        if m.dirty_regs:
            for c in sorted(m.n_regs):
                n = m.n_regs[c]
                if m.mt:
                    add("  std::array<std::array<uint32_t, %d>, %d> dr%d_;"
                        % (n, m.threads, c))
                    add("  std::array<uint32_t, %d> nd%d_;"
                        % (m.threads, c))
                    add("  std::array<std::array<uint8_t, %d>, %d> dp%d_;"
                        % (n, m.threads, c))
                else:
                    add("  std::array<uint32_t, %d> dr%d_;" % (n, c))
                    add("  uint32_t nd%d_;" % c)
                    if not m.commit_changed:
                        add("  std::array<uint8_t, %d> dp%d_;" % (n, c))
        for v in m.mem_vars:
            add("  std::vector<%s> mem_%s;"
                % (_type_of(m.mem_cls[v["id"]]), m.mem_name[v["id"]]))
        add("  uint64_t cycle_;")
        add("  bool finished_;")
        if m.mt:
            add("  alignas(64) std::atomic<uint32_t> bar_count_;")
            add("  alignas(64) std::atomic<uint32_t> bar_sense_;")
            add("  alignas(64) std::atomic<uint32_t> or_slots_[2][%d];"
                % m.threads)
            add("  std::atomic<uint32_t> step_gen_;")
            add("  std::atomic<uint32_t> commit_gen_;")
            add("  uint32_t step_cmd_[2];")
            add("  uint32_t mt_main_sense_;")
            add("  uint8_t inputs_dirty_;")
            add("  std::atomic<uint8_t> stop_;")
            add("  std::vector<std::thread> workers_;")
        if m.profile_mt != "none":
            add("  FILE* mt_fp_;")
            add("  bool mt_full_;")
            add("  uint8_t mt_phase_;")
            add("  uint8_t mt_seed_[%d];" % m.n_words)
            add("  uint8_t mt_eval_[%d];" % m.n_words)
            add("  uint8_t mt_seen_[%d];" % m.n_words)
            add("  std::vector<uint16_t> mt_edges_;")
            add("  uint32_t mt_settle_edges_;")
            add("  uint32_t mt_settle_neval_;")
            add("  uint64_t mt_settle_ops_;")
            add("  uint64_t mt_left_total_;")
            add("  int mt_last_src_;")
            add("  std::vector<uint64_t> mt_eval_count_;")
            add("  std::vector<uint32_t> mt_pair_count_;")
        if m.profile:
            add("  uint64_t profile_groups_checked_;")
            add("  uint64_t profile_groups_active_;")
            add("  uint64_t profile_ops_evaluated_;")
        if m.lazy_pre:
            add("  bool in_dirty_;")
        if m.pass_profile:
            add("  uint64_t pp_steps_;")
            add("  uint64_t pp_settle_calls_;")
            add("  uint64_t pp_words_checked_[2];")
            add("  uint64_t pp_words_active_[2];")
            add("  uint64_t pp_bit_checks_[2];")
            add("  uint64_t pp_group_exec_[2];")
            add("  uint64_t pp_ops_[2];")
            add("  uint64_t pp_dup_;")
            add("  uint64_t pp_reg_evals_;")
            add("  uint64_t pp_reg_changes_;")
            add("  uint64_t pp_reg_act_;")
            add("  uint64_t pp_left_words_;")
            add("  std::array<uint32_t, %d> pp_stamp_;" % m.n_groups)
            add("  std::array<uint32_t, %d> pp_gcount_;" % m.n_groups)
            add("  std::array<uint64_t, 256> pp_fhist_;")
            add("  std::array<uint64_t, %d> pp_bitfreq_;"
                % _ACTIVE_WIDTH)
        add("};")
        add("")
        add("/// Number of top-level ports (inputs then outputs).")
        add("int gsim_port_count();")
        add("/// Name of port i.")
        add("const char* gsim_port_name(int i);")
        add("/// True when port i is a top-level input.")
        add("bool gsim_port_is_input(int i);")
        add("/// Number of 64-bit words in port i's value.")
        add("int gsim_port_lane_count(int i);")
        add("/// 64-bit word lane of port i; lanes are little-endian.")
        add("uint64_t gsim_port_get_lane(const GsimModel& m, int i, int lane);")
        add("/// Set top-level input port i from little-endian 64-bit lanes.")
        add("void gsim_port_set_lanes(GsimModel& m, int i, const uint64_t* "
            "lanes, int n);")
        add("/// Current low 64-bit word of port i.")
        add("uint64_t gsim_port_get(const GsimModel& m, int i);")
        add("/// Set the low 64-bit word of top-level input port i.")
        add("void gsim_port_set(GsimModel& m, int i, uint64_t v);")
        return "\n".join(lines) + "\n"

    def _port_cname(self, v):
        if v["kind"] == "input":
            return self.m.input_name[v["id"]]
        return self.m.output_name[v["id"]]

    def _port_type(self, v):
        if int(v["width"]) <= 64:
            return "uint64_t"
        return "std::array<uint64_t, GSIM_LANES>"

    def _n_chunks(self):
        return (self.m.n_words + self.m.settle_words - 1) // self.m.settle_words

    def _slice_n_chunks(self, q):
        words = self.m.slice_words[q]
        return max(1, (len(words) + self.m.settle_words - 1) //
                   self.m.settle_words)

    def _emit_mt_runtime(self, add):
        m = self.m
        add("static const uint8_t mt_owner_[%d] = {%s};"
            % (m.n_groups, ", ".join(str(x) for x in m.owner)))
        add("")
        add("static inline void mt_merge_words(uint64_t v, uint8_t* d) {")
        add("  for (int _k = 0; _k < 8; ++_k)")
        add("    d[_k] |= (uint8_t)(v >> (8 * _k));")
        add("}")
        add("")
        add("void GsimModel::mt_pin(int q) {")
        add("  const char* _s = std::getenv(\"GSIM_MT_PIN\");")
        add("  if (_s == nullptr || _s[0] == 0) return;")
        add("  char _buf[128];")
        add("  std::strncpy(_buf, _s, sizeof(_buf) - 1);")
        add("  _buf[sizeof(_buf) - 1] = 0;")
        add("  int _cpus[8];")
        add("  int _n = 0;")
        add("  for (char* _p = std::strtok(_buf, \",\");")
        add("       _p != nullptr && _n < 8; _p = std::strtok(nullptr, \",\"))")
        add("    _cpus[_n++] = std::atoi(_p);")
        add("  if (_n == 0) return;")
        add("  cpu_set_t _set;")
        add("  CPU_ZERO(&_set);")
        add("  CPU_SET(_cpus[q % _n], &_set);")
        add("  pthread_setaffinity_np(pthread_self(), sizeof(_set), &_set);")
        add("}")
        add("")
        add("uint32_t GsimModel::mt_barrier(int q, uint32_t& sense, "
            "uint32_t add) {")
        add("  uint32_t _s = sense & 1u;")
        add("  or_slots_[_s][q].store(add, std::memory_order_relaxed);")
        add("  uint32_t _arrived = bar_count_.fetch_add("
            "1, std::memory_order_acq_rel) + 1;")
        add("  if (_arrived == %d) {" % m.threads)
        add("    bar_count_.store(0, std::memory_order_relaxed);")
        add("    bar_sense_.store(sense ^ 1u, std::memory_order_release);")
        add("  } else {")
        add("    uint32_t _spins = 0;")
        add("    while (bar_sense_.load(std::memory_order_acquire) == sense) {")
        add("      asm volatile(\"pause\" ::: \"memory\");")
        add("      if ((++_spins & 0x3ffu) == 0) sched_yield();")
        add("    }")
        add("  }")
        add("  uint32_t _total = 0;")
        add("  for (int _i = 0; _i < %d; ++_i)" % m.threads)
        add("    _total |= or_slots_[_s][_i].load("
            "std::memory_order_relaxed);")
        add("  sense ^= 1u;")
        add("  return _total;")
        add("}")
        add("")
        add("void GsimModel::mt_drain_one(int q, int p) {")
        add("  for (int w = 0; w < %d; ++w) {" % m.n_inbox)
        add("    uint64_t v = inbox_[p][q][w].load("
            "std::memory_order_relaxed);")
        add("    if (v == 0) continue;")
        add("    v = inbox_[p][q][w].exchange(0, std::memory_order_acquire);")
        add("    if (v) mt_merge_words(v, &myact_[q][w * 8]);")
        add("  }")
        add("}")
        add("")
        add("void GsimModel::mt_poll_one(int q, int p, int w) {")
        add("  uint64_t v = inbox_[p][q][w].load("
            "std::memory_order_relaxed);")
        add("  if (v == 0) return;")
        add("  v = inbox_[p][q][w].exchange(0, std::memory_order_acquire);")
        add("  if (v) mt_merge_words(v, &myact_[q][w * 8]);")
        add("}")
        add("")
        add("void GsimModel::mt_poll_block(int q, int w) {")
        add("  switch (q) {")
        for q in range(m.threads):
            live = [p for p in range(m.threads) if m.inbox_live[p][q]]
            add("    case %d:" % q)
            for p in live:
                add("      mt_poll_one(%d, %d, w);" % (q, p))
            add("      break;")
        add("    default: break;")
        add("  }")
        add("}")
        add("")
        add("void GsimModel::mt_settle(int q, uint32_t& sense) {")
        add("  uint32_t _total;")
        add("  do {")
        add("    uint32_t _cross = mt_pass(q);")
        add("    _total = mt_barrier(q, sense, _cross);")
        add("  } while (_total != 0);")
        add("}")
        add("")
        add("uint32_t GsimModel::mt_pass(int q) {")
        add("  switch (q) {")
        for q in range(m.threads):
            add("    case %d: {" % q)
            add("      uint32_t buf = pass_parity_[%d];" % q)
            if m.absorb == "bitmap":
                add("      mt_clear_%d(buf);" % q)
                add("      mt_drain_%d(buf ^ 1);" % q)
                add("      uint32_t cross = mt_slice_%d();" % q)
                add("      cross += mt_flush_%d(buf);" % q)
                add("      pass_parity_[%d] = buf ^ 1;" % q)
                add("      return cross;")
            else:
                add("      (void)buf;")
                add("      mt_drain_%d(0);" % q)
                add("      return mt_slice_%d();" % q)
            add("    }")
        add("    default: return 0;")
        add("  }")
        add("}")
        add("")

    def _emit_mt_slices(self, add):
        m = self.m
        for q in range(m.threads):
            words = m.slice_words[q]
            live = [p for p in range(m.threads) if m.inbox_live[p][q]]
            add("void GsimModel::mt_drain_%d(int buf) {" % q)
            if m.absorb == "bitmap":
                for p in range(m.threads):
                    for w in range(m.n_pending):
                        add("  { uint64_t v = pending_[buf][%d][%d][%d];"
                            % (p, q, w))
                        add("    if (v) mt_merge_words(v, &myact_[%d][%d]); }"
                            % (q, w * 8))
            else:
                for p in live:
                    add("  (void)buf;")
                    add("  mt_drain_one(%d, %d);" % (q, p))
            add("}")
            add("")
            add("void GsimModel::mt_clear_%d(int buf) {" % q)
            if m.absorb == "bitmap":
                for p in range(m.threads):
                    for w in range(m.n_pending):
                        add("  pending_[buf][%d][%d][%d] = 0;"
                            % (q, p, w))
            else:
                add("  (void)buf;")
            add("}")
            add("")
            targets = [p for p in range(m.threads) if m.inbox_live[q][p]]
            add("uint32_t GsimModel::mt_flush_%d(int buf) {" % q)
            add("  uint32_t n = 0;")
            add("  uint64_t v;")
            if m.absorb == "bitmap":
                for p in targets:
                    for w in range(m.n_pending):
                        add("  v = out_[%d][%d][%d];" % (q, p, w))
                        add("  if (v) { out_[%d][%d][%d] = 0; "
                            "pending_[buf][%d][%d][%d] = v; ++n; }"
                            % (q, p, w, q, p, w))
            else:
                for p in targets:
                    for w in range(m.n_inbox):
                        add("  v = out_[%d][%d][%d];" % (q, p, w))
                        add("  if (v) { out_[%d][%d][%d] = 0; "
                            "inbox_[%d][%d][%d].fetch_or(v, "
                            "std::memory_order_release); ++n; }"
                            % (q, p, w, q, p, w))
            add("  return n;")
            add("}")
            add("")
            self.mt_q = q
            n_chunks = self._slice_n_chunks(q)
            poll_by_word = dict(m.poll_lists[q])
            for k in range(n_chunks):
                chunk = words[k * m.settle_words:(k + 1) * m.settle_words]
                add("uint32_t GsimModel::settle_s%d_c%d() {" % (q, k))
                add("  uint32_t cross = 0;")
                for w in chunk:
                    if m.absorb == "poll":
                        for p in poll_by_word.get(w, []):
                            add("  mt_poll_one(%d, %d, %d);"
                                % (q, p, w // 8))
                    n_valid = min(_ACTIVE_WIDTH,
                                  m.n_groups - w * _ACTIVE_WIDTH)
                    if n_valid <= 0:
                        continue
                    add("  if (myact_[%d][%d]) {" % (q, w))
                    add("    uint8_t f = myact_[%d][%d];" % (q, w))
                    add("    myact_[%d][%d] = 0;" % (q, w))
                    for b in range(n_valid):
                        gid = w * _ACTIVE_WIDTH + b
                        if m.owner[gid] != q:
                            continue
                        body, _ctx = self._group_body(gid)
                        if not body:
                            continue
                        add("    if (f & 0x%02X) {" % (1 << b))
                        for ln in body:
                            add("      " + ln)
                        add("    }")
                    add("  }")
                if m.absorb == "poll":
                    add("  cross += mt_flush_%d(0);" % q)
                add("  return cross;")
                add("}")
                add("")
            add("uint32_t GsimModel::mt_slice_%d() {" % q)
            add("  uint32_t cross = 0;")
            for k in range(n_chunks):
                add("  cross += settle_s%d_c%d();" % (q, k))
            if m.absorb != "bitmap":
                add("  cross += mt_flush_%d(0);" % q)
            add("  return cross;")
            add("}")
            add("")
        add("void GsimModel::mt_worker(int q) {")
        add("  mt_pin(q);")
        add("  uint32_t sense = 0;")
        add("  uint32_t g = 0;")
        add("  for (;;) {")
        add("    uint32_t _spins = 0;")
        add("    while (step_gen_.load(std::memory_order_acquire) == g) {")
        add("      asm volatile(\"pause\" ::: \"memory\");")
        add("      if ((++_spins & 0x3ffu) == 0) sched_yield();")
        add("      if (stop_.load(std::memory_order_relaxed) != 0) return;")
        add("    }")
        add("    g = step_gen_.load(std::memory_order_relaxed);")
        add("    if (stop_.load(std::memory_order_relaxed) != 0) return;")
        add("    if (step_cmd_[g & 1u] != 0) mt_settle(q, sense);")
        add("    _spins = 0;")
        add("    while (commit_gen_.load(std::memory_order_acquire) < g) {")
        add("      asm volatile(\"pause\" ::: \"memory\");")
        add("      if ((++_spins & 0x3ffu) == 0) sched_yield();")
        add("    }")
        add("    mt_settle(q, sense);")
        add("  }")
        add("}")
        add("")
        add("GsimModel::~GsimModel() {")
        add("  stop_.store(1, std::memory_order_relaxed);")
        add("  step_gen_.fetch_add(1, std::memory_order_release);")
        add("  for (size_t _i = 0; _i < workers_.size(); ++_i)")
        add("    workers_[_i].join();")
        add("}")
        add("")

    def _emit_mt_commit(self, add):
        m = self.m
        add("void GsimModel::commit() {")
        if m.dirty_regs:
            for c in sorted(m.n_regs):
                per = {}
                for nid in m.reg_nodes:
                    _vid, rc, idx = m.reg_slot[nid]
                    if rc == c:
                        per[idx] = m.reg_act[nid]
                vals = []
                offs = [0]
                for idx in range(m.n_regs[c]):
                    vals.extend(per.get(idx, []))
                    offs.append(len(vals))
                add("  static const uint32_t raoff%d_[%d] = {%s};"
                    % (c, len(offs), ", ".join(str(x) for x in offs)))
                add("  static const uint32_t raenc%d_[%d] = {%s};"
                    % (c, max(1, len(vals)),
                       ", ".join(str(x) for x in vals) if vals else "0"))
            for c in sorted(m.n_regs):
                add("  for (int _t = 0; _t < %d; ++_t) {" % m.threads)
                add("    for (uint32_t _i = 0; _i < nd%d_[_t]; ++_i) {" % c)
                add("      uint32_t _r = dr%d_[_t][_i]; dp%d_[_t][_r] = 0;"
                    % (c, c))
                add("      %s _nv = reg_next_buf%d_[_r];"
                    % (_type_of(c), c))
                add("      if (_nv != reg%d_[_r]) { reg%d_[_r] = _nv;"
                    % (c, c))
                add("        for (uint32_t _a = raoff%d_[_r]; "
                    "_a < raoff%d_[_r + 1]; ++_a) {" % (c, c))
                add("          uint32_t _e = raenc%d_[_a]; "
                    "myact_[_e >> 16][(_e >> 8) & 0xFF] |= (uint8_t)_e; }"
                    % c)
                add("      }")
                add("    }")
                add("  }")
                add("  nd%d_.fill(0);" % c)
        else:
            for nid in m.reg_nodes:
                vid, c, idx = m.reg_slot[nid]
                add("  { %s _nv = reg_next_buf%d_[%d];"
                    % (_type_of(c), c, idx))
                add("    if (_nv != reg%d_[%d]) { reg%d_[%d] = _nv;"
                    % (c, idx, c, idx))
                for s in self._activation(m.reg_readers.get(nid, [])):
                    add("      " + s)
                add("    } }")
        for v in m.mem_vars:
            add("  bool _mw_%d = false;" % v["id"])
        for sid in m.mem_writes:
            wi = m.mem_write_index[sid]
            s = self.eir.sinks[sid]
            mv = self.eir.var(s["mem"])
            depth = int(mv.get("array", {}).get("depth", 0)) if mv.get("array") \
                else 0
            mc = m.mem_cls[s["mem"]]
            add("  if (mw_en_[%d]) { uint64_t _a = mw_addr_[%d];" % (wi, wi))
            add("    if (_a < %d) mem_%s[_a] = mw_data%d_[%d];"
                % (depth, m.mem_name[s["mem"]], mc, wi))
            add("    _mw_%d = true; }" % s["mem"])
        for v in m.mem_vars:
            add("  if (_mw_%d) {" % v["id"])
            for s in self._activation(m.mem_read_groups.get(v["id"], [])):
                add("    " + s)
            add("  }")
        for sid in m.side_sinks:
            si = m.side_index[sid]
            s = self.eir.sinks[sid]
            add("  if (side_en_[%d]) {" % si)
            if s["kind"] == "display":
                add("    fputs(side_buf_[%d].c_str(), stdout); "
                    "fputc('\\n', stdout); fflush(stdout);" % si)
            else:
                fd = int(s.get("fd", 1))
                add("    { FILE* _fp = (%d == 2) ? stderr : stdout; "
                    "fputs(side_buf_[%d].c_str(), _fp); fflush(_fp); }"
                    % (fd, si))
            add("  }")
        add("}")
        add("")

    def _emit_mt_step(self, add):
        add("void GsimModel::step() {")
        add("  uint32_t _g = step_gen_.load(std::memory_order_relaxed) + 1u;")
        add("  uint32_t _pre = inputs_dirty_ ? 1u : 0u;")
        add("  step_cmd_[_g & 1u] = _pre;")
        add("  step_gen_.store(_g, std::memory_order_release);")
        add("  if (_pre != 0) {")
        add("    mt_settle(0, mt_main_sense_);")
        add("    inputs_dirty_ = 0;")
        add("  }")
        add("  commit();")
        add("  commit_gen_.store(_g, std::memory_order_release);")
        add("  mt_settle(0, mt_main_sense_);")
        add("  cycle_++;")
        add("}")
        add("")

    def _emit_mt_ctor_init(self, add):
        m = self.m
        add("  bar_count_.store(0, std::memory_order_relaxed);")
        add("  bar_sense_.store(0, std::memory_order_relaxed);")
        add("  for (int _s = 0; _s < 2; ++_s)")
        add("    for (int _q = 0; _q < %d; ++_q)" % m.threads)
        add("      or_slots_[_s][_q].store(0, std::memory_order_relaxed);")
        add("  step_gen_.store(0, std::memory_order_relaxed);")
        add("  commit_gen_.store(0, std::memory_order_relaxed);")
        add("  step_cmd_[0] = 0;")
        add("  step_cmd_[1] = 0;")
        add("  mt_main_sense_ = 0;")
        add("  inputs_dirty_ = 1;")
        add("  stop_.store(0, std::memory_order_relaxed);")
        add("  std::memset(myact_, 0, sizeof(myact_));")
        add("  std::memset(out_, 0, sizeof(out_));")
        add("  std::memset(pending_, 0, sizeof(pending_));")
        add("  pass_parity_.fill(0);")
        for q in range(m.threads):
            for w in range(m.n_words):
                n_valid = min(_ACTIVE_WIDTH,
                              m.n_groups - w * _ACTIVE_WIDTH)
                mask = 0
                for b in range(max(0, n_valid)):
                    gid = w * _ACTIVE_WIDTH + b
                    if m.owner[gid] == q:
                        mask |= 1 << b
                if mask:
                    add("  myact_[%d][%d] = 0x%02X;" % (q, w, mask))
        add("  for (int _p = 0; _p < %d; ++_p)" % m.threads)
        add("    for (int _q = 0; _q < %d; ++_q)" % m.threads)
        add("      for (int _w = 0; _w < %d; ++_w)" % m.n_inbox_pad)
        add("        inbox_[_p][_q][_w].store(0, "
            "std::memory_order_relaxed);")
        add("  mt_pin(0);")
        add("  workers_.reserve(%d);" % (m.threads - 1))
        for q in range(1, m.threads):
            add("  workers_.emplace_back(&GsimModel::mt_worker, this, %d);"
                % q)

    def _scope_fields(self, gids):
        reads = set()
        writes = set()
        for gid in gids:
            for nid in self.m.group_nodes[gid]:
                f = self.m.field_idx.get(nid)
                if f is not None and f[0] == 0:
                    writes.add(f)
                n = self.eir.node(nid)
                trees = []
                if n.get("expr") is not None:
                    trees.append(n["expr"])
                for sid in self.m.group_sinks[gid]:
                    trees.extend(self.m._sink_trees(self.eir.sinks[sid]))
                for t in trees:
                    for ref in self.eir.refs(t):
                        f = self.m.field_idx.get(ref)
                        if f is not None and f[0] == 0:
                            reads.add(f)
        return reads, writes

    def _cache_lines(self, fields, indent, init):
        out = []
        for c, idx in sorted(fields):
            if init:
                out.append("%suint64_t v64_%d = fv64_[%d];"
                           % (indent, idx, idx))
            else:
                out.append("%sif (v64_%d != fv64_[%d]) fv64_[%d] = v64_%d;"
                           % (indent, idx, idx, idx, idx))
        return out

    def _word_cache(self, gids):
        if self.m.field_cache != "word":
            return {}, set()
        reads, writes = self._scope_fields(gids)
        fields = (reads & writes if self.m.field_cache_subset == "live"
                  else reads | writes)
        if not fields or len(fields) > self.m.field_cache_max:
            return {}, set()
        return {f: "v64_%d" % f[1] for f in fields}, writes & fields

    def _source(self):
        m = self.m
        lines = []
        add = lines.append
        add('#include "model.h"')
        add("#include <cstdint>")
        add("#include <cstdio>")
        add("#include <cstring>")
        add("#include <cstdlib>")
        add("#include <string>")
        add("#include <vector>")
        add("#include <array>")
        if m.mt:
            add("#include <atomic>")
            add("#include <thread>")
            add("#include <pthread.h>")
            add("#include <sched.h>")
        add("")
        add(self.helpers)
        add("")

        if m.mt:
            self._emit_mt_runtime(add)
            self._emit_mt_slices(add)
        else:
            for k in range(self._n_chunks()):
                start = k * m.settle_words
                end = min(m.n_words, start + m.settle_words)
                if m.pass_profile:
                    add("void GsimModel::settle_pc%d(int _phase) {" % k)
                else:
                    add("void GsimModel::settle_c%d() {" % k)
                chunk_cache = {}
                chunk_writes = set()
                if m.field_cache == "chunk" and not m.mt:
                    gids = range(start * _ACTIVE_WIDTH,
                                 min(m.n_groups, end * _ACTIVE_WIDTH))
                    reads, writes = self._scope_fields(gids)
                    fields = reads | writes
                    if fields and len(fields) <= m.field_cache_max:
                        chunk_cache = {f: "v64_%d" % f[1] for f in fields}
                        chunk_writes = writes
                        for ln in self._cache_lines(fields, "  ", True):
                            add(ln)
                for w in range(start, end):
                    n_valid = min(_ACTIVE_WIDTH, m.n_groups - w * _ACTIVE_WIDTH)
                    if n_valid <= 0:
                        continue
                    if m.pass_profile:
                        add("  pp_words_checked_[_phase]++;")
                        add("  if (active_[%d]) { pp_words_active_[_phase]++;"
                            " ++pp_fhist_[active_[%d]];" % (w, w))
                    elif m.profile:
                        add("  if (active_[%d]) { profile_groups_checked_ += %d;"
                            % (w, n_valid))
                    else:
                        add("  if (active_[%d]) {" % w)
                    add("    uint8_t f = active_[%d];" % w)
                    add("    active_[%d] = 0;" % w)
                    word_cache = {}
                    word_writes = set()
                    if m.field_cache == "word" and not m.mt:
                        gids = range(w * _ACTIVE_WIDTH,
                                     min(m.n_groups,
                                         (w + 1) * _ACTIVE_WIDTH))
                        word_cache, word_writes = self._word_cache(gids)
                        for ln in self._cache_lines(word_cache.keys(), "    ",
                                                    True):
                            add(ln)
                    self._field_cache = word_cache or chunk_cache
                    if m.pass_profile:
                        add("    pp_bit_checks_[_phase] += %d;" % n_valid)
                        for b in range(n_valid):
                            add("    pp_bitfreq_[%d] += (f >> %d) & 1;"
                                % (b, b))
                    bins = []
                    for b in range(n_valid):
                        gid = w * _ACTIVE_WIDTH + b
                        body = []
                        for nid in m.group_nodes[gid]:
                            if m.inlined.get(nid):
                                continue
                            if m.field.get(nid):
                                continue
                            n = self.eir.node(nid)
                            if n["kind"] in ("comb", "mem_read"):
                                body.append("%s l%d;"
                                            % (_type_of(m.node_cls[nid]), nid))
                        cand = self._group_candidates(gid)
                        ctx = _CseCtx(cand) if cand else None
                        for nid in m.group_nodes[gid]:
                            if m.inlined.get(nid):
                                continue
                            self._emit_node_assign(nid, body, ctx)
                        for sid in m.group_sinks[gid]:
                            self._emit_sink(sid, body, ctx)
                        if not body:
                            continue
                        ops = m.group_ops(gid)
                        if ctx is not None:
                            ops -= ctx.saved
                        if ops < 0:
                            ops = 0
                        self.cse_saved += ctx.saved if ctx is not None else 0
                        bins.append((b, gid, body, ops))
                    if m.dispatch == "switch":
                        add("    while (f) {")
                        add("      int _b = __builtin_ctz((unsigned)f);")
                        add("      f = (uint8_t)(f & (f - 1));")
                        add("      switch (_b) {")
                        for b, gid, body, ops in bins:
                            add("      case %d: {" % b)
                            if m.pass_profile:
                                add("        if (pp_stamp_[%d] == "
                                    "(uint32_t)pp_steps_) ++pp_dup_; "
                                    "pp_stamp_[%d] = (uint32_t)pp_steps_; "
                                    "pp_group_exec_[_phase]++; ++pp_gcount_[%d]; "
                                    "pp_ops_[_phase] += %d;"
                                    % (gid, gid, gid, ops))
                            elif m.profile:
                                add("        profile_groups_active_++; "
                                    "profile_ops_evaluated_ += %d;" % ops)
                            for ln in body:
                                add("        " + ln)
                            add("      } break;")
                        add("      default: break;")
                        add("      }")
                        add("    }")
                    elif m.dispatch == "goto":
                        add("    static const void* const jt%d_[%d] = {%s};"
                            % (w, n_valid, ", ".join(
                                "&&J%d_%d" % (w, b) for b in range(n_valid))))
                        add("    while (f) {")
                        add("      int _b = __builtin_ctz((unsigned)f);")
                        add("      f = (uint8_t)(f & (f - 1));")
                        add("      goto *jt%d_[_b];" % w)
                        for b, gid, body, ops in bins:
                            add("      J%d_%d: {" % (w, b))
                            if m.pass_profile:
                                add("        if (pp_stamp_[%d] == "
                                    "(uint32_t)pp_steps_) ++pp_dup_; "
                                    "pp_stamp_[%d] = (uint32_t)pp_steps_; "
                                    "pp_group_exec_[_phase]++; ++pp_gcount_[%d]; "
                                    "pp_ops_[_phase] += %d;"
                                    % (gid, gid, gid, ops))
                            elif m.profile:
                                add("        profile_groups_active_++; "
                                    "profile_ops_evaluated_ += %d;" % ops)
                            for ln in body:
                                add("        " + ln)
                            add("      } goto J%d_next;" % w)
                        add("      J%d_next:;" % w)
                        add("    }")
                    else:
                        for b, gid, body, ops in bins:
                            if m.pass_profile:
                                add("    if (f & 0x%02X) { "
                                    "if (pp_stamp_[%d] == (uint32_t)pp_steps_) "
                                    "++pp_dup_; pp_stamp_[%d] = "
                                    "(uint32_t)pp_steps_; pp_group_exec_[_phase]++;"
                                    " ++pp_gcount_[%d]; pp_ops_[_phase] += %d;"
                                    % (1 << b, gid, gid, gid, ops))
                            elif m.profile:
                                add("    if (f & 0x%02X) { "
                                    "profile_groups_active_++; "
                                    "profile_ops_evaluated_ += %d;"
                                    % (1 << b, ops))
                            else:
                                add("    if (f & 0x%02X) {" % (1 << b))
                            for ln in body:
                                add("      " + ln)
                            add("    }")
                    if word_cache:
                        for ln in self._cache_lines(word_writes, "    ", False):
                            add(ln)
                    self._field_cache = chunk_cache
                    add("  }")
                if chunk_cache:
                    for ln in self._cache_lines(chunk_writes, "  ", False):
                        add(ln)
                self._field_cache = {}
                add("}")
                add("")
    
            if m.pass_profile:
                add("void GsimModel::settle_p(int _phase) {")
                add("  pp_settle_calls_++;")
                for k in range(self._n_chunks()):
                    add("  settle_pc%d(_phase);" % k)
                add("}")
                add("")
                add("void GsimModel::settle() {")
                add("  settle_p(0);")
                add("}")
                add("")
            else:
                add("void GsimModel::settle() {")
                for k in range(self._n_chunks()):
                    add("  settle_c%d();" % k)
                add("}")
                add("")
    
        add("void GsimModel::commit() {")
        if m.dirty_regs:
            act = {}
            for c in sorted(m.n_regs):
                per = {}
                for nid in m.reg_nodes:
                    _vid, rc, idx = m.reg_slot[nid]
                    if rc == c:
                        per[idx] = m.reg_act[nid]
                vals = []
                offs = [0]
                for idx in range(m.n_regs[c]):
                    vals.extend(per.get(idx, []))
                    offs.append(len(vals))
                act[c] = (offs, vals)
                add("  static const uint32_t raoff%d_[%d] = {%s};"
                    % (c, len(offs), ", ".join(str(x) for x in offs)))
                add("  static const uint32_t raenc%d_[%d] = {%s};"
                    % (c, max(1, len(vals)),
                       ", ".join(str(x) for x in vals) if vals else "0"))
            for c in sorted(m.n_regs):
                if m.mt:
                    add("  for (int _t = 0; _t < %d; ++_t) {" % m.threads)
                    add("    for (uint32_t _i = 0; _i < nd%d_[_t]; ++_i) {"
                        % c)
                    add("      uint32_t _r = dr%d_[_t][_i]; "
                        "dp%d_[_t][_r] = 0;" % (c, c))
                    add("      %s _nv = reg_next_buf%d_[_r];"
                        % (_type_of(c), c))
                    add("      if (_nv != reg%d_[_r]) { reg%d_[_r] = _nv;"
                        % (c, c))
                    add("        for (uint32_t _a = raoff%d_[_r]; "
                        "_a < raoff%d_[_r + 1]; ++_a) {" % (c, c))
                    add("          uint32_t _e = raenc%d_[_a]; "
                        "myact_[_e >> 16][(_e >> 8) & 0xFF] |= (uint8_t)_e; }"
                        % c)
                    add("      }")
                    add("    }")
                    add("  }")
                    add("  nd%d_.fill(0);" % c)
                else:
                    add("  for (uint32_t _i = 0; _i < nd%d_; ++_i) {" % c)
                    if m.commit_changed:
                        add("    uint32_t _r = dr%d_[_i];" % c)
                    else:
                        add("    uint32_t _r = dr%d_[_i]; dp%d_[_r] = 0;"
                            % (c, c))
                    add("    %s _nv = reg_next_buf%d_[_r];"
                        % (_type_of(c), c))
                    if m.pass_profile:
                        add("    ++pp_reg_evals_;")
                        add("    pp_reg_changes_ += (_nv != reg%d_[_r]);" % c)
                    add("    if (_nv != reg%d_[_r]) { reg%d_[_r] = _nv;"
                        % (c, c))
                    add("      for (uint32_t _a = raoff%d_[_r]; "
                        "_a < raoff%d_[_r + 1]; ++_a) {"
                        % (c, c))
                    if m.pass_profile:
                        add("        ++pp_reg_act_;")
                    add("        uint32_t _e = raenc%d_[_a]; "
                        "active_[_e >> 8] |= (uint8_t)_e; }" % c)
                    add("    }")
                    add("  }")
                    add("  nd%d_ = 0;" % c)
        else:
            for nid in m.reg_nodes:
                vid, c, idx = m.reg_slot[nid]
                add("  { %s _nv = reg_next_buf%d_[%d];"
                    % (_type_of(c), c, idx))
                add("    if (_nv != reg%d_[%d]) { reg%d_[%d] = _nv;"
                    % (c, idx, c, idx))
                for s in self._activation(m.reg_readers.get(nid, [])):
                    add("      " + s)
                add("    } }")
        for v in m.mem_vars:
            add("  bool _mw_%d = false;" % v["id"])
        for sid in m.mem_writes:
            wi = m.mem_write_index[sid]
            s = m.eir.sinks[sid]
            mv = self.eir.var(s["mem"])
            depth = int(mv.get("array", {}).get("depth", 0)) if mv.get("array") \
                else 0
            mc = m.mem_cls[s["mem"]]
            add("  if (mw_en_[%d]) { uint64_t _a = mw_addr_[%d];" % (wi, wi))
            add("    if (_a < %d) mem_%s[_a] = mw_data%d_[%d];"
                % (depth, m.mem_name[s["mem"]], mc, wi))
            add("    _mw_%d = true; }" % s["mem"])
        for v in m.mem_vars:
            add("  if (_mw_%d) {" % v["id"])
            for s in self._activation(m.mem_read_groups.get(v["id"], [])):
                add("    " + s)
            add("  }")
        for sid in m.side_sinks:
            si = m.side_index[sid]
            s = m.eir.sinks[sid]
            add("  if (side_en_[%d]) {" % si)
            if s["kind"] == "display":
                add("    fputs(side_buf_[%d].c_str(), stdout); "
                    "fputc('\\n', stdout); fflush(stdout);" % si)
            else:
                fd = int(s.get("fd", 1))
                add("    { FILE* _fp = (%d == 2) ? stderr : stdout; "
                    "fputs(side_buf_[%d].c_str(), _fp); fflush(_fp); }"
                    % (fd, si))
            add("  }")
        add("}")
        add("")

        if m.mt:
            self._emit_mt_step(add)
        else:
            add("void GsimModel::step() {")
            if m.lazy_pre:
                add("  if (in_dirty_) { in_dirty_ = false; settle(); }")
            if m.pass_profile:
                add("  pp_steps_++;")
                if not m.lazy_pre:
                    add("  settle_p(0);")
                add("  commit();")
                add("  settle_p(1);")
                add("  { uint64_t _lw = 0;")
                for w in range(m.n_words):
                    add("    _lw += (active_[%d] != 0);" % w)
                add("    pp_left_words_ += _lw; }")
            else:
                if not m.lazy_pre:
                    add("  settle();")
                add("  commit();")
                add("  settle();")
            add("  cycle_++;")
            add("}")
            add("")

        add("GsimModel::GsimModel() {")
        for reason in m.unsupported:
            add("  fprintf(stderr, \"%%s\\n\", %s);"
                % cxx_string("unsupported: " + str(reason)))
        if m.unsupported:
            add("  std::abort();")
        add("  cycle_ = 0;")
        add("  finished_ = false;")
        if m.lazy_pre:
            add("  in_dirty_ = true;")
        for c in m.classes:
            add("  %s.fill(%s);" % (_arr_of(c), _zero_of(c)))
        if m.mt:
            for c in m.classes:
                if m.n_fields_a.get(c, 0):
                    add("  for (auto& _a : %s) _a.store(%s, "
                        "std::memory_order_relaxed);"
                        % (_arr_a_of(c), _zero_of(c)))
        for c in m.classes:
            add("  reg%d_.fill(%s);" % (c, _zero_of(c)))
            add("  reg_next_buf%d_.fill(%s);" % (c, _zero_of(c)))
        if not m.mt:
            for w in range(m.n_words):
                n_valid = min(_ACTIVE_WIDTH, m.n_groups - w * _ACTIVE_WIDTH)
                mask = (1 << max(0, n_valid)) - 1
                add("  active_[%d] = 0x%02X;" % (w, mask))
        if m.dirty_regs:
            for c in sorted(m.n_regs):
                if m.mt:
                    add("  nd%d_.fill(0);" % c)
                    add("  for (int _t = 0; _t < %d; ++_t)"
                        % m.threads)
                    add("    dp%d_[_t].fill(0);" % c)
                else:
                    add("  nd%d_ = 0;" % c)
                    if not m.commit_changed:
                        add("  dp%d_.fill(0);" % c)
        add("  mw_en_.fill(0);")
        add("  mw_addr_.fill(0);")
        for c in sorted(set(m.mw_data_cls.values())) if m.mw_data_cls else []:
            add("  mw_data%d_.fill(%s);" % (c, _zero_of(c)))
        add("  side_en_.fill(0);")
        for v in m.eir.vars:
            if v["kind"] == "input":
                add("  in_%s = %s;" % (m.input_name[v["id"]],
                                      _zero_of(m.input_cls[v["id"]])))
        for nid in m.reg_nodes:
            vid, c, idx = m.reg_slot[nid]
            v = self.eir.var(vid)
            add("  reg%d_[%d] = %s;" % (c, idx, _lit(
                int(str(v.get("init", "0")), 10), int(v["width"]), c)))
        for v in m.mem_vars:
            depth = int(v.get("array", {}).get("depth", 0)) if v.get("array") \
                else 0
            add("  mem_%s.assign(%d, %s);"
                % (m.mem_name[v["id"]], depth, _zero_of(m.mem_cls[v["id"]])))
        if m.profile:
            add("  profile_groups_checked_ = 0;")
            add("  profile_groups_active_ = 0;")
            add("  profile_ops_evaluated_ = 0;")
        if m.pass_profile:
            add("  pp_steps_ = 0;")
            add("  pp_settle_calls_ = 0;")
            add("  for (int _i = 0; _i < 2; ++_i) {")
            add("    pp_words_checked_[_i] = 0;")
            add("    pp_words_active_[_i] = 0;")
            add("    pp_bit_checks_[_i] = 0;")
            add("    pp_group_exec_[_i] = 0;")
            add("    pp_ops_[_i] = 0;")
            add("  }")
            add("  pp_dup_ = 0;")
            add("  pp_reg_evals_ = 0;")
            add("  pp_reg_changes_ = 0;")
            add("  pp_reg_act_ = 0;")
            add("  pp_left_words_ = 0;")
            add("  pp_stamp_.fill(0);")
            add("  pp_gcount_.fill(0);")
            add("  pp_fhist_.fill(0);")
            add("  pp_bitfreq_.fill(0);")
        if m.mt:
            self._emit_mt_ctor_init(add)
        add("}")
        add("")

        if m.pass_profile:
            add("GsimModel::~GsimModel() {")
            add("  std::fprintf(stderr, \"PASSSTAT steps=%llu settles=%llu \"")
            add("      \"pre[words=%llu active=%llu bits=%llu exec=%llu "
                "ops=%llu] \"")
            add("      \"post[words=%llu active=%llu bits=%llu exec=%llu "
                "ops=%llu] dup=%llu\\n\",")
            add("      (unsigned long long)pp_steps_,")
            add("      (unsigned long long)pp_settle_calls_,")
            add("      (unsigned long long)pp_words_checked_[0],")
            add("      (unsigned long long)pp_words_active_[0],")
            add("      (unsigned long long)pp_bit_checks_[0],")
            add("      (unsigned long long)pp_group_exec_[0],")
            add("      (unsigned long long)pp_ops_[0],")
            add("      (unsigned long long)pp_words_checked_[1],")
            add("      (unsigned long long)pp_words_active_[1],")
            add("      (unsigned long long)pp_bit_checks_[1],")
            add("      (unsigned long long)pp_group_exec_[1],")
            add("      (unsigned long long)pp_ops_[1],")
            add("      (unsigned long long)pp_dup_);")
            add("  std::fprintf(stderr, \"REGSTAT evals=%llu changes=%llu "
                "act=%llu left_words=%llu\\n\",")
            add("      (unsigned long long)pp_reg_evals_,")
            add("      (unsigned long long)pp_reg_changes_,")
            add("      (unsigned long long)pp_reg_act_,")
            add("      (unsigned long long)pp_left_words_);")
            add("  std::fprintf(stderr, \"GCOUNT\");")
            add("  for (int _i = 0; _i < %d; ++_i) "
                "std::fprintf(stderr, \" %%u\", pp_gcount_[_i]);" % m.n_groups)
            add("  std::fprintf(stderr, \"\\n\");")
            add("  std::fprintf(stderr, \"FHIST\");")
            add("  for (int _i = 0; _i < 256; ++_i) "
                "std::fprintf(stderr, \" %llu\", "
                "(unsigned long long)pp_fhist_[_i]);")
            add("  std::fprintf(stderr, \"\\n\");")
            add("  std::fprintf(stderr, \"BITFREQ\");")
            add("  for (int _i = 0; _i < %d; ++_i) "
                "std::fprintf(stderr, \" %%llu\", "
                "(unsigned long long)pp_bitfreq_[_i]);" % _ACTIVE_WIDTH)
            add("  std::fprintf(stderr, \"\\n\");")
            add("}")
            add("")

        add("uint64_t GsimModel::cycle() const { return cycle_; }")
        add("bool GsimModel::finished() const { return finished_; }")
        add("")

        def emit_port_value(expr, cls):
            add("  std::array<uint64_t, GSIM_LANES> r{};")
            if cls == 1:
                add("  gs_u128 _x = %s;" % expr)
                add("  r[0] = (uint64_t)_x; r[1] = (uint64_t)(_x >> 64);")
            elif cls >= 2:
                add("  %s _x = %s;" % (_type_of(cls), expr))
                add("  for (int i = 0; i < %d; ++i) r[i] = _x.l[i];" % cls)
            add("  return r;")

        for v, kind in m.ports:
            if kind != "input":
                continue
            cname = self._port_cname(v)
            ic = m.input_name[v["id"]]
            vc = m.input_cls[v["id"]]
            width = int(v["width"])
            if width <= 64:
                add("void GsimModel::set_%s(uint64_t val) {" % cname)
                if width < 64:
                    add("  val &= 0x%XULL;" % _mask_lit(width))
                add("  if (val != in_%s) {" % ic)
                add("    in_%s = val;" % ic)
                act = self._activation(m.input_readers.get(v["id"], []))
                for s in act:
                    add("    " + s)
                if m.mt:
                    add("    inputs_dirty_ = 1;")
                if m.lazy_pre and act:
                    add("    in_dirty_ = true;")
                add("  }")
                add("}")
                add("uint64_t GsimModel::get_%s() const { return in_%s; }"
                    % (cname, ic))
            else:
                add("void GsimModel::set_%s(const std::array<uint64_t, "
                    "GSIM_LANES>& v) {" % cname)
                if vc == 1:
                    add("  gs_u128 val = (((gs_u128)v[1]) << 64) | v[0];")
                else:
                    add("  %s val = %s;" % (_type_of(vc), _zero_of(vc)))
                    add("  for (int i = 0; i < %d; ++i) val.l[i] = v[i];" % vc)
                add("  val = %s;" % self._mask("val", vc, width))
                add("  if (val != in_%s) {" % ic)
                add("    in_%s = val;" % ic)
                act = self._activation(m.input_readers.get(v["id"], []))
                for s in act:
                    add("    " + s)
                if m.mt:
                    add("    inputs_dirty_ = 1;")
                if m.lazy_pre and act:
                    add("    in_dirty_ = true;")
                add("  }")
                add("}")
                add("std::array<uint64_t, GSIM_LANES> GsimModel::get_%s() "
                    "const {" % cname)
                emit_port_value("in_%s" % ic, vc)
                add("}")

        for v, kind in m.ports:
            if kind != "output":
                continue
            cname = self._port_cname(v)
            add("%s GsimModel::get_%s() const {" % (self._port_type(v), cname))
            width = int(v["width"])
            nid = m.driver_node.get(v["id"])
            if nid is None:
                if width <= 64:
                    add("  return 0;")
                else:
                    add("  std::array<uint64_t, GSIM_LANES> r{};")
                    add("  return r;")
            else:
                n = self.eir.node(nid)
                c = m.node_cls[nid]
                if n["kind"] == "input":
                    expr = "in_%s" % m.input_name[n["var"]]
                elif n["kind"] == "reg":
                    _vid, c, idx = m.reg_slot[nid]
                    expr = "reg%d_[%d]" % (c, idx)
                else:
                    if self._field_is_atomic(nid):
                        c, _fi = m.field_aidx[nid]
                    else:
                        c, _fi = m.field_idx[nid]
                    expr = self._field_read(nid)
                if width <= 64:
                    add("  return %s;" % self._cvt(expr, c, 0))
                else:
                    emit_port_value(expr, c)
            add("}")

        for v, kind in m.ports:
            if kind != "reg":
                continue
            cname = self._port_cname(v)
            c = clsv(int(v["width"]))
            nid = None
            for rn in m.reg_nodes:
                if self.eir.node(rn)["var"] == v["id"]:
                    nid = rn
                    break
            if nid is None:
                add("%s GsimModel::get_%s() const { return %s; }"
                    % (self._port_type(v), cname, _zero_of(c)))
                continue
            _vid, c, idx = m.reg_slot[nid]
            expr = "reg%d_[%d]" % (c, idx)
            add("%s GsimModel::get_%s() const {" % (self._port_type(v), cname))
            if int(v["width"]) <= 64:
                add("  return %s;" % expr)
            else:
                emit_port_value(expr, c)
            add("}")

        if m.profile:
            add("uint64_t GsimModel::profile_groups_checked() const { return "
                "profile_groups_checked_; }")
            add("uint64_t GsimModel::profile_groups_active() const { return "
                "profile_groups_active_; }")
            add("uint64_t GsimModel::profile_ops_evaluated() const { return "
                "profile_ops_evaluated_; }")
        add("")

        add("int gsim_port_count() { return %d; }" % len(m.ports))
        add("const char* gsim_port_name(int i) {")
        add("  static const char* const names[%d] = {%s};"
            % (len(m.ports), ", ".join(cxx_string(v["name"])
                                       for v, _k in m.ports)))
        add("  return (i >= 0 && i < %d) ? names[i] : \"\";" % len(m.ports))
        add("}")
        add("bool gsim_port_is_input(int i) {")
        add("  static const bool inputs[%d] = {%s};"
            % (len(m.ports), ", ".join("true" if k == "input" else "false"
                                       for _v, k in m.ports)))
        add("  return (i >= 0 && i < %d) ? inputs[i] : false;" % len(m.ports))
        add("}")
        add("int gsim_port_lane_count(int i) {")
        add("  static const int counts[%d] = {%s};"
            % (len(m.ports), ", ".join(str(max(1, (int(v["width"]) + 63) // 64))
                                       for v, _k in m.ports)))
        add("  return (i >= 0 && i < %d) ? counts[i] : 0;" % len(m.ports))
        add("}")
        add("uint64_t gsim_port_get_lane(const GsimModel& m, int i, int lane) {")
        add("  (void)m; (void)lane;")
        add("  switch (i) {")
        for i, (v, _k) in enumerate(m.ports):
            cname = self._port_cname(v)
            if int(v["width"]) <= 64:
                add("    case %d: return (lane == 0) ? m.get_%s() : 0;"
                    % (i, cname))
            else:
                add("    case %d: { auto a = m.get_%s(); "
                    "return (lane >= 0 && lane < GSIM_LANES) ? a[lane] : 0; }"
                    % (i, cname))
        add("    default: return 0;")
        add("  }")
        add("}")
        add("void gsim_port_set_lanes(GsimModel& m, int i, const uint64_t* lanes, "
            "int n) {")
        add("  (void)m; (void)lanes; (void)n;")
        add("  switch (i) {")
        for i, (v, k) in enumerate(m.ports):
            if k != "input":
                add("    case %d: break;" % i)
                continue
            cname = self._port_cname(v)
            if int(v["width"]) <= 64:
                add("    case %d: m.set_%s(n > 0 ? lanes[0] : 0); break;"
                    % (i, cname))
            else:
                add("    case %d: { std::array<uint64_t, GSIM_LANES> a{}; "
                    "for (int k = 0; k < n && k < GSIM_LANES; ++k) "
                    "a[k] = lanes[k]; m.set_%s(a); break; }" % (i, cname))
        add("    default: break;")
        add("  }")
        add("}")
        add("uint64_t gsim_port_get(const GsimModel& m, int i) {")
        add("  return gsim_port_get_lane(m, i, 0);")
        add("}")
        add("void gsim_port_set(GsimModel& m, int i, uint64_t v) {")
        add("  gsim_port_set_lanes(m, i, &v, 1);")
        add("}")
        return "\n".join(lines) + "\n"

    def generate(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        header = self._header()
        source = self._source()
        self.m.stats["cse_max_ops"] = self.m.cse_max_ops
        self.m.stats["cse_locals"] = self.cse_locals
        self.m.stats["cse_saved_ops"] = self.cse_saved
        with open(os.path.join(out_dir, "model.h"), "w") as f:
            f.write(header)
        with open(os.path.join(out_dir, "model.cpp"), "w") as f:
            f.write(source)
        with open(os.path.join(out_dir, "stats.json"), "w") as f:
            json.dump(self.m.stats, f, sort_keys=True, indent=2)
        return self.m


def generate(eir_path, out_dir, groups_path="auto", cap=35, profile=False,
             inline=True, dirty_regs=False, policy="cost", cse_max_ops=0,
             settle_words=_WORDS_PER_FUNC, activation="maskor",
             pass_profile=False, lazy_pre=True, dispatch="chain",
             group_heat=None, commit_changed=True, threads=1,
             partition="auto", absorb="defer", field_cache="off",
             field_cache_max=32, field_cache_subset="all"):
    obj = _load_json(eir_path)
    eir = _Eir(obj)
    groups = _load_groups(groups_path, eir, cap)
    if group_heat is not None:
        heat = _load_json(group_heat)
        if isinstance(heat, dict):
            heat = heat.get("groups", heat.get("counts", []))
        groups = _reorder_groups_by_heat(eir, groups, heat)
    model = _Model(eir, groups, profile=profile, inline=inline,
                   dirty_regs=dirty_regs, policy=policy,
                   cse_max_ops=cse_max_ops, settle_words=settle_words,
                   activation=activation, pass_profile=pass_profile,
                   lazy_pre=lazy_pre, dispatch=dispatch,
                   commit_changed=commit_changed, threads=threads,
                   partition=partition, absorb=absorb,
                   field_cache=field_cache, field_cache_max=field_cache_max,
                   field_cache_subset=field_cache_subset)
    emitter = _Emitter(model)
    emitter.generate(out_dir)
    return model


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--eir", required=True)
    p.add_argument("--groups", default="auto")
    p.add_argument("--cap", type=int, default=35)
    p.add_argument("--out", required=True)
    p.add_argument("--profile", action="store_true")
    p.add_argument("--policy", default="cost")
    p.add_argument("--no-inline", action="store_true")
    p.add_argument("--dirty-regs", action="store_true")
    p.add_argument("--cse-max-ops", type=int, default=0)
    p.add_argument("--settle-chunk", type=int, default=_WORDS_PER_FUNC)
    p.add_argument("--activation", choices=("branch", "maskor", "hybrid"),
                   default="maskor")
    p.add_argument("--pass-profile", action="store_true")
    p.add_argument("--lazy-pre", dest="lazy_pre", action="store_true",
                   default=True)
    p.add_argument("--no-lazy-pre", dest="lazy_pre", action="store_false")
    p.add_argument("--dispatch", choices=("chain", "switch", "goto"),
                   default="chain")
    p.add_argument("--group-heat", default=None)
    p.add_argument("--commit-changed", dest="commit_changed",
                   action="store_true", default=True)
    p.add_argument("--no-commit-changed", dest="commit_changed",
                   action="store_false")
    p.add_argument("--field-cache", choices=("off", "word", "chunk"),
                   default="off")
    p.add_argument("--field-cache-max", type=int, default=32)
    p.add_argument("--field-cache-subset", choices=("all", "live"),
                   default="all")
    p.add_argument("--threads", type=int, default=1)
    p.add_argument("--partition", default="auto")
    p.add_argument("--mt-absorb", choices=("defer", "poll", "bitmap"),
                   default="defer")
    args = p.parse_args(argv)
    model = generate(args.eir, args.out, groups_path=args.groups,
                     cap=args.cap, profile=args.profile,
                     inline=not args.no_inline, dirty_regs=args.dirty_regs,
                     policy=args.policy, cse_max_ops=args.cse_max_ops,
                     settle_words=args.settle_chunk,
                     activation=args.activation,
                     pass_profile=args.pass_profile,
                     lazy_pre=args.lazy_pre, dispatch=args.dispatch,
                     group_heat=args.group_heat,
                     commit_changed=args.commit_changed,
                     threads=args.threads, partition=args.partition,
                     absorb=args.mt_absorb,
                     field_cache=args.field_cache,
                     field_cache_max=args.field_cache_max,
                     field_cache_subset=args.field_cache_subset)
    print(json.dumps(model.stats, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
