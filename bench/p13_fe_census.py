#!/usr/bin/env python3
"""P13 read-only front-end census.

Compares four representations of the same NPC design:

  gsim-topo   GSIM graph after AST2Graph + TopoSort (raw FIRRTL primitive DAG)
  gsim-final  GSIM graph after its own optimization pipeline
  ast         Verilator --json-only AST (before gsim-sv-proto extraction)
  v1ir        gsim-sv-ir v1 (Verilator AST after extraction, before EIR fusion)
  eir         gsim-sv-eir (after fusion/materialization)

Only reads inputs; writes JSON summaries.

Usage:
  python3 bench/p13_fe_census.py \
      --gsim-topo /home/abc/p13/gsim_topo/riscv32e_npc_SimTop_0TopoSort.json \
      --gsim-final /home/abc/p13/gsim_final/riscv32e_npc_SimTop_0Final.json \
      --ast /home/abc/gsim-sv-proto/ir/tmp/objflat/Vriscv32e_npc_SimTop.tree.json \
      --ir /home/abc/gsim-sv-proto/out/npc.ir.json \
      --ir-pruned /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
      --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
      --out-dir bench/results/p13
"""

import argparse
import collections
import json
import os
import sys

SIZE_BUCKETS = (
    ("0", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3-4", 3, 4),
    ("5-8", 5, 8), ("9-16", 9, 16), ("17-32", 17, 32),
    ("33-64", 33, 64), ("65-128", 65, 128), ("129-512", 129, 512),
    ("513+", 513, 1 << 60),
)

WIDTH_BUCKETS = (
    ("0", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3-4", 3, 4),
    ("5-8", 5, 8), ("9-16", 9, 16), ("17-32", 17, 32),
    ("33-64", 33, 64), ("65-128", 65, 128), (">128", 129, 1 << 60),
)

# Canonical operation classes.  Structural ops (bundle concat/slice,
# extension, constants, aliases) are counted separately so that the
# arithmetic/compare/mux counts stay comparable across front ends.
CANON = {
    # mux / control
    "mux": ("OP_MUX", "OP_WHEN", "mux", "COND"),
    "when": ("OP_WHEN",),
    # integer arithmetic
    "add": ("OP_ADD", "add", "ADD"),
    "sub": ("OP_SUB", "sub", "SUB"),
    "mul": ("OP_MUL", "mul", "MUL"),
    "div": ("OP_DIV", "div", "DIV"),
    "rem": ("OP_REM", "mod", "MOD"),
    "neg": ("OP_NEG", "neg", "NEGATE"),
    # compare
    "eq": ("OP_EQ", "eq", "EQ"),
    "ne": ("OP_NEQ", "ne", "NEQ"),
    "lt": ("OP_LT", "lt", "LT", "LTS"),
    "le": ("OP_LEQ", "le", "LTE"),
    "gt": ("OP_GT", "gt", "GT", "GTS"),
    "ge": ("OP_GEQ", "ge", "GTE"),
    # bitwise / logical
    "and": ("OP_AND", "and", "AND"),
    "or": ("OP_OR", "or", "OR"),
    "xor": ("OP_XOR", "xor", "XOR"),
    "not": ("OP_NOT", "not", "lognot", "NOT"),
    "logand": ("logand", "LOGAND"),
    "logor": ("logor", "LOGOR"),
    # reductions
    "redand": ("OP_ANDR", "redand", "REDAND"),
    "redor": ("OP_ORR", "redor", "REDOR"),
    "redxor": ("OP_XORR", "redxor", "REDXOR"),
    # shifts
    "shl": ("OP_SHL", "OP_DSHL", "shl", "SHIFTL"),
    "shr": ("OP_SHR", "OP_DSHR", "shr", "sar", "SHIFTR", "SHIFTRS"),
    # structural select / concat / extend
    "slice": ("OP_BITS", "OP_BITS_NOSHIFT", "OP_HEAD", "OP_TAIL",
              "slice", "SEL"),
    "index": ("OP_INDEX", "OP_INDEX_INT", "index", "ARRAYSEL"),
    "concat": ("OP_CAT", "concat", "CONCAT"),
    "extend": ("OP_PAD", "OP_ASUINT", "OP_ASSINT", "OP_CVT",
               "zext", "sext", "EXTEND"),
    "replicate": ("OP_REPLICATE", "replicate", "REPLICATE"),
    # memory / interaction
    "mem_read": ("OP_READ_MEM", "mem_read"),
    "mem_write": ("OP_WRITE_MEM", "mem_write"),
    "fwrite": ("fwrite", "FWRITE"),
    "display": ("display", "DISPLAY"),
    "printf": ("OP_PRINTF",),
    "assert": ("OP_ASSERT", "assert"),
    # state / leaf
    "const": ("OP_INT", "const", "CONST"),
    "var": ("OP_EMPTY", "var", "VARREF", "VAR"),
    "reg_next": ("reg_next",),
    "input": ("OP_INP",),
    # fallbacks
    "other": ("OP_EXT_FUNC", "OP_GROUP", "OP_INVALID", "OP_RESET",
              "OP_SEXT", "OP_STMT_SEQ", "OP_STMT_WHEN", "OP_STMT_NODE"),
}

OP_TO_CANON = {}
for canon, names in CANON.items():
    for name in names:
        OP_TO_CANON[name] = canon

# Operations that are pure computation (no state, no constant, no alias).
STRUCTURAL = frozenset(("const", "var", "slice", "index", "concat", "extend",
                        "replicate", "reg_next", "input", "mem_read",
                        "mem_write", "fwrite", "display", "printf", "assert",
                        "other"))


def canon(op):
    return OP_TO_CANON.get(op, "other")


def bucket(value, buckets):
    for name, low, high in buckets:
        if low <= value <= high:
            return name
    return buckets[-1][0]


def hist(values, buckets):
    out = collections.OrderedDict((name, 0) for name, _l, _h in buckets)
    for value in values:
        out[bucket(value, buckets)] += 1
    return out


def pctl(values, ps=(0.5, 0.9, 0.99)):
    if not values:
        return {}
    ordered = sorted(values)
    n = len(ordered)
    out = {}
    for p in ps:
        idx = min(n - 1, max(0, int(round(p * (n - 1)))))
        out["p%d" % int(p * 100)] = ordered[idx]
    out["mean"] = round(sum(ordered) / n, 3)
    out["max"] = ordered[-1]
    return out


def op_summary(raw_counts):
    """Return canonical histogram, raw histogram and computation totals."""
    canon_counts = collections.Counter()
    for op, count in raw_counts.items():
        canon_counts[canon(op)] += count
    comp = sum(count for cls, count in canon_counts.items()
               if cls not in STRUCTURAL and cls != "when")
    structural = sum(canon_counts.get(cls, 0) for cls in
                     ("slice", "concat", "extend", "replicate", "index"))
    when = canon_counts.get("when", 0)
    return {
        "raw_ops": dict(sorted(raw_counts.items(), key=lambda kv: -kv[1])),
        "canon_ops": dict(sorted(canon_counts.items(), key=lambda kv: -kv[1])),
        "computation_ops": comp,
        "structural_ops": structural,
        "when": when,
        "data_ops": comp + structural + when,
        "mux": canon_counts.get("mux", 0),
        "slice": canon_counts.get("slice", 0),
        "concat": canon_counts.get("concat", 0),
        "extend": canon_counts.get("extend", 0),
        "eq": canon_counts.get("eq", 0),
        "not": canon_counts.get("not", 0),
        "add": canon_counts.get("add", 0),
    }


# --------------------------------------------------------------------------
# GSIM graph JSON
# --------------------------------------------------------------------------

GSIM_SOURCE_TYPES = frozenset((
    "NODE_INP", "NODE_REG_SRC", "NODE_READER", "NODE_READWRITER",
    "NODE_SPECIAL", "NODE_EXT_IN",
))
GSIM_DRIVER_TYPES = frozenset(("NODE_REG_DST", "NODE_OUT", "NODE_WRITER"))


def census_gsim(path):
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    nodes = doc["nodes"]
    edges = doc["edges"]
    by_name = {node["name"]: node for node in nodes}
    node_type = {node["name"]: node["type"] for node in nodes}
    in_edges = collections.defaultdict(set)
    for src, dst in edges:
        in_edges[dst].add(src)

    raw_ops = collections.Counter()
    tree_sizes = []
    local_tree_ops = []
    widths = []
    deps = {}
    root_op = {}
    node_width = {}
    has_tree = {}
    for node in nodes:
        name = node["name"]
        refs = set()
        trees = node.get("assignTrees") or []
        local_ops = 0
        for tree in trees:
            enodes = tree["nodes"]
            tree_sizes.append(len(enodes))
            local_tree_ops.append(sum(1 for e in enodes if e["op"] != "OP_EMPTY"))
            root = enodes[tree["root"]]
            raw_ops[root["op"]] += 1
            if root["width"] >= 0:
                widths.append(root["width"])
            for e in enodes:
                if e.get("node"):
                    refs.add(e["node"])
                if e["op"] == "OP_EMPTY" and e.get("node") == name:
                    pass
        deps[name] = refs | in_edges.get(name, set())
        has_tree[name] = bool(trees)
        root_op[name] = (enodes[trees[-1]["root"]]["op"] if trees else None)
        node_width[name] = (max(0, enodes[trees[-1]["root"]]["width"])
                            if trees else 0)

    # Cone support: transitive closure over node references, rooted at every
    # state-next / output driver.  Support leaves are graph source nodes.
    drivers = [node["name"] for node in nodes if node["type"] in GSIM_DRIVER_TYPES]
    cone_ops = []
    support = []
    support_bits = []
    for root in drivers:
        seen = set()
        stack = [root]
        srcs = set()
        ops = 0
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            ntype = node_type.get(cur)
            if ntype in GSIM_SOURCE_TYPES:
                if ntype != "NODE_INP" or cur not in ("clock", "reset"):
                    srcs.add(cur)
                continue
            if ntype not in ("NODE_REG_DST", "NODE_OUT", "NODE_WRITER"):
                # count only computation nodes inside the cone
                if has_tree.get(cur) and root_op.get(cur) not in (
                        "OP_INT", "OP_EMPTY", "OP_INDEX_INT"):
                    ops += 1
            for dep in deps.get(cur, ()):  # expand referenced signals
                if dep not in seen:
                    stack.append(dep)
        cone_ops.append(ops)
        support.append(len(srcs))
        support_bits.append(sum(node_width.get(s, 0) for s in srcs))

    return {
        "source": "gsim",
        "path": path,
        "nodes": len(nodes),
        "edges": len(edges),
        "node_types": dict(collections.Counter(n["type"] for n in nodes).most_common()),
        "drivers": len(drivers),
        "trees": len(tree_sizes),
        "tree_nodes": sum(tree_sizes),
        "op_summary": op_summary(raw_ops),
        "tree_size_hist": hist(tree_sizes, SIZE_BUCKETS),
        "tree_size_pct": pctl(tree_sizes),
        "local_tree_ops_hist": hist(local_tree_ops, SIZE_BUCKETS),
        "width_hist": hist(widths, WIDTH_BUCKETS),
        "width_pct": pctl(widths),
        "unspecified_width_share": round(
            1.0 - len(widths) / max(1, len(tree_sizes)), 4),
        "cone_ops_hist": hist(cone_ops, SIZE_BUCKETS),
        "cone_ops_pct": pctl(cone_ops),
        "support_hist": hist(support, SIZE_BUCKETS),
        "support_pct": pctl(support),
        "support_bits_pct": pctl(support_bits),
    }


# --------------------------------------------------------------------------
# gsim-sv-ir v1
# --------------------------------------------------------------------------

def census_v1ir(path):
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    ops = doc["ops"]
    vars_ = doc["vars"]
    by_id = {op["id"]: op for op in ops}
    var_kind = {var["id"]: var["kind"] for var in vars_}
    var_name = {var["id"]: var["name"] for var in vars_}
    var_width = {var["id"]: var["width"] for var in vars_}
    raw_ops = collections.Counter(op["op"] for op in ops)
    widths = [op["width"] for op in ops if op.get("width", 0) > 0]

    deps = {op["id"]: op.get("args", ()) for op in ops}

    # Roots: register next-state, memory writes and top outputs.  Every
    # computation that matters is reachable from one of these.
    out_vars = {var["id"] for var in vars_ if var["kind"] == "output"}
    roots = set()
    for op in ops:
        if op["op"] in ("reg_next", "mem_write", "fwrite", "display"):
            roots.add(op["id"])
    for drv in doc.get("drivers", ()):
        if drv["var"] in out_vars:
            roots.add(drv["op"])

    cone_ops = []
    support = []
    support_bits = []
    support_state = []
    for root in roots:
        seen = set()
        stack = [root]
        srcs = set()
        state = set()
        ops_n = 0
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            op = by_id.get(cur)
            if op is None:
                continue
            cls = canon(op["op"])
            if op["op"] in ("var", "mem_read"):
                if op["op"] == "var" and var_name.get(op.get("var")) in (
                        "clock", "reset"):
                    pass
                else:
                    srcs.add(("var", op.get("var")) if op["op"] == "var"
                             else ("mem", op.get("mem")))
                if op["op"] == "var" and var_kind.get(op.get("var")) == "reg":
                    state.add(op.get("var"))
            elif op["op"] not in ("const", "reg_next", "mem_write", "fwrite",
                                  "display"):
                if cls not in STRUCTURAL:
                    ops_n += 1
            for dep in deps.get(cur, ()):
                if dep not in seen:
                    stack.append(dep)
        cone_ops.append(ops_n)
        support.append(len(srcs))
        support_bits.append(sum(var_width.get(item[1], 0)
                                for item in srcs if item[0] == "var"))
        support_state.append(len(state))

    gen_vars = [var for var in vars_ if "_GEN_" in var["name"]]
    return {
        "source": "v1ir",
        "path": path,
        "format": doc.get("format"),
        "ops": len(ops),
        "vars": len(vars_),
        "var_kinds": dict(collections.Counter(v["kind"] for v in vars_).most_common()),
        "drivers": len(doc.get("drivers", ())),
        "roots": len(roots),
        "gen_vars": len(gen_vars),
        "op_summary": op_summary(raw_ops),
        "width_hist": hist(widths, WIDTH_BUCKETS),
        "width_pct": pctl(widths),
        "max_width": max(widths) if widths else 0,
        "cone_ops_hist": hist(cone_ops, SIZE_BUCKETS),
        "cone_ops_pct": pctl(cone_ops),
        "support_hist": hist(support, SIZE_BUCKETS),
        "support_pct": pctl(support),
        "support_bits_pct": pctl(support_bits),
        "support_state_pct": pctl(support_state),
    }


# --------------------------------------------------------------------------
# gsim-sv-eir
# --------------------------------------------------------------------------

def _eir_iter(tree):
    stack = [tree]
    while stack:
        cur = stack.pop()
        yield cur
        if "op" in cur:
            stack.extend(reversed(cur.get("args", ())))


def _eir_walk(tree):
    """Return (op count, leaf node ids, op widths)."""
    nops = 0
    nodes = []
    widths = []
    for cur in _eir_iter(tree):
        if "op" in cur:
            nops += 1
            widths.append(cur.get("width", 0))
        elif "node" in cur:
            nodes.append(cur["node"])
    return nops, nodes, widths


def census_eir(path):
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    nodes = doc["nodes"]
    sinks = doc["sinks"]
    by_id = {node["id"]: node for node in nodes}
    kind = {node["id"]: node["kind"] for node in nodes}
    var_name = {var["id"]: var["name"] for var in doc["vars"]}
    raw_ops = collections.Counter()
    tree_sizes = []
    widths = []
    local = []

    # Root trees = every materialized combinational expression, every
    # register next-state expression, and every sink expression.
    # Global op census: every materialized expression plus every sink tree.
    all_trees = []
    for node in nodes:
        if node.get("expr") is not None:
            all_trees.append(node["expr"])
    for sink in sinks:
        for key in ("addr", "data", "enable"):
            if key in sink:
                all_trees.append(sink[key])
        for tree in sink.get("args", ()):
            all_trees.append(tree)

    for tree in all_trees:
        nops, _leaves, _twidths = _eir_walk(tree)
        local.append(nops)
        for cur in _eir_iter(tree):
            if "op" in cur:
                raw_ops[cur["op"]] += 1
                if cur.get("width", 0) > 0:
                    widths.append(cur["width"])

    # Cone roots match the v1-IR root set: state next-state expressions,
    # sinks, and top outputs (not every materialized comb node, which would
    # bias the distribution toward tiny fan-out nodes).
    roots = []
    for node in nodes:
        if node["kind"] == "reg" and node.get("expr") is not None:
            roots.append(("node", node["id"], node["expr"]))
    for sink in sinks:
        for key in ("addr", "data", "enable"):
            if key in sink:
                roots.append(("sink", sink["id"], sink[key]))
        for tree in sink.get("args", ()):
            roots.append(("sink", sink["id"], tree))
    for nid in doc.get("outputs", ()):
        node = by_id.get(nid)
        if node is not None and node.get("expr") is not None:
            roots.append(("output", nid, node["expr"]))

    # Cone expansion through materialized nodes.
    cone_ops = []
    support = []
    support_bits = []
    support_state = []
    for rkind, rid, tree in roots:
        seen_nodes = set()
        stack = [tree]
        srcs = set()
        state = set()
        nops = 0
        while stack:
            cur = stack.pop()
            if "op" in cur:
                nops += 1
                for arg in cur.get("args", ()):
                    stack.append(arg)
            elif "node" in cur:
                nid = cur["node"]
                if nid in seen_nodes:
                    continue
                seen_nodes.add(nid)
                nkind = kind.get(nid)
                if nkind == "input":
                    var_id = by_id[nid].get("var")
                    if var_id is None or var_name.get(var_id) not in (
                            "clock", "reset"):
                        srcs.add(nid)
                elif nkind == "reg":
                    srcs.add(nid)
                    state.add(nid)
                else:
                    if nkind == "mem_read":
                        srcs.add(nid)
                    expr = by_id[nid].get("expr")
                    if expr is not None:
                        stack.append(expr)
        cone_ops.append(nops)
        support.append(len(srcs))
        support_bits.append(sum(by_id[nid].get("width", 0) for nid in srcs))
        support_state.append(len(state))

    gen_vars = [var for var in doc["vars"] if "_GEN_" in var["name"]]
    return {
        "source": "eir",
        "path": path,
        "nodes": len(nodes),
        "sinks": len(sinks),
        "node_kinds": dict(collections.Counter(n["kind"] for n in nodes).most_common()),
        "roots": len(roots),
        "gen_vars": len(gen_vars),
        "op_summary": op_summary(raw_ops),
        "tree_nodes": sum(local),
        "tree_size_hist": hist(local, SIZE_BUCKETS),
        "tree_size_pct": pctl(local),
        "width_hist": hist(widths, WIDTH_BUCKETS),
        "width_pct": pctl(widths),
        "max_width": max(widths) if widths else 0,
        "cone_ops_hist": hist(cone_ops, SIZE_BUCKETS),
        "cone_ops_pct": pctl(cone_ops),
        "support_hist": hist(support, SIZE_BUCKETS),
        "support_pct": pctl(support),
        "support_bits_pct": pctl(support_bits),
        "support_state_pct": pctl(support_state),
        "declared_stats": doc.get("stats", {}),
    }


# --------------------------------------------------------------------------
# Verilator raw AST (--json-only)
# --------------------------------------------------------------------------

AST_EXPR_TYPES = frozenset((
    "ADD", "SUB", "MUL", "DIV", "MOD", "NEGATE", "EQ", "NEQ", "LT", "LTS",
    "LTE", "GT", "GTS", "GTE", "AND", "OR", "XOR", "NOT", "LOGAND",
    "LOGOR", "REDAND", "REDOR", "REDXOR", "COND", "SEL", "CONCAT",
    "REPLICATE", "EXTEND", "SHIFTL", "SHIFTR", "SHIFTRS", "ARRAYSEL",
    "CONST", "VARREF",
))


def _ast_width(node, types, depth=0):
    if node is None or depth > 12:
        return None
    t = types.get(node.get("dtypep"))
    if t is None:
        return None
    if t.get("type") == "BASICDTYPE":
        rng = t.get("range")
        if rng:
            a, b = rng.split(":")
            return abs(int(a) - int(b)) + 1
        if t.get("keyword") == "string":
            return None
        return 1
    if t.get("type") == "UNPACKARRAYDTYPE":
        return _ast_width(t, types, depth + 1)
    if t.get("type") == "VOIDDTYPE":
        return 0
    return None


def _ast_children(node):
    """Yield direct child AST nodes in field order (expressions only)."""
    for key in ("rhsp", "lhsp", "condp", "thenp", "elsep", "exprp",
                "fromp", "lsbp", "msbp", "sizep", "widthp", "valuep",
                "initp", "pinsp", "stmtsp", "itemsp", "condsp"):
        value = node.get(key)
        if isinstance(value, dict):
            yield value
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield item


def _ast_rhs(node, types, out=None):
    """Collect expression op counts and VARREF var addresses in a subtree."""
    if out is None:
        out = {"ops": collections.Counter(), "vars": set(),
               "widths": [], "nops": 0}
    if isinstance(node, list):
        for item in node:
            _ast_rhs(item, types, out)
        return out
    if not isinstance(node, dict):
        return out
    ntype = node.get("type")
    if ntype in AST_EXPR_TYPES:
        out["nops"] += 1
        out["ops"][ntype] += 1
        width = _ast_width(node, types)
        if width is not None and width > 0:
            out["widths"].append(width)
        if ntype == "VARREF":
            out["vars"].add(node.get("varp") or node.get("name"))
    for child in _ast_children(node):
        _ast_rhs(child, types, out)
    return out


def census_ast(path):
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    type_table = None
    for item in doc.get("miscsp", ()):
        if item.get("type") == "TYPETABLE":
            type_table = item
            break
    types = {}
    if type_table:
        for item in type_table.get("typesp", ()):
            types[item.get("addr")] = item

    raw_ops = collections.Counter()
    assign_ops = []
    assign_support = []
    assign_widths = []
    gen_vars = set()

    # Global expression-node census.  AST nodes live only in expressions, so
    # this is the closest analogue to a primitive-op histogram; it also picks
    # up case/if condition expressions that the per-assignment walk skips.
    control = collections.Counter()
    dtype_names = collections.Counter()

    def walk_expr(node):
        if isinstance(node, dict):
            ntype = node.get("type")
            if ntype in AST_EXPR_TYPES:
                raw_ops[ntype] += 1
                width = _ast_width(node, types)
                if width is not None and width > 0:
                    assign_widths.append(width)
            if ntype in ("CASE", "CASEITEM", "CASEZ", "IF", "ALWAYS",
                         "ASSIGNW", "ASSIGN", "ASSIGNDLY"):
                control[ntype] += 1
            if ntype == "VAR":
                dtype_names[str(node.get("dtypeName"))] += 1
            for value in node.values():
                walk_expr(value)
        elif isinstance(node, list):
            for value in node:
                walk_expr(value)

    walk_expr(doc.get("modulesp", ()))

    def walk_module(node):
        if not isinstance(node, dict):
            return
        ntype = node.get("type")
        if ntype == "VAR" and "_GEN_" in (node.get("name") or ""):
            gen_vars.add(node.get("addr"))
        if ntype in ("ASSIGNW", "ASSIGN", "ASSIGNDLY", "INITIAL", "ALWAYS"):
            rhs = node.get("rhsp")
            if ntype in ("ASSIGNW", "ASSIGN", "ASSIGNDLY") and rhs:
                info = _ast_rhs(rhs, types)
                # condition of an assignment (case/if) adds control support
                assign_ops.append(info["nops"])
                assign_support.append(len(info["vars"]))
            # recurse into statement bodies (always/case/if) but not into
            # the already-counted assignment RHS twice
            for key in ("stmtsp", "itemsp", "thensp", "elsesp", "condsp",
                        "scopep", "blocksp"):
                value = node.get(key)
                if isinstance(value, list):
                    for item in value:
                        walk_module(item)
                elif isinstance(value, dict):
                    walk_module(value)
            return
        for key in ("stmtsp", "itemsp", "thensp", "elsesp", "condsp",
                    "scopep", "blocksp", "modulesp"):
            value = node.get(key)
            if isinstance(value, list):
                for item in value:
                    walk_module(item)
            elif isinstance(value, dict):
                walk_module(value)

    for module in doc.get("modulesp", ()):
        walk_module(module)

    by_type = {t.get("addr"): t for t in types.values()}
    return {
        "source": "ast",
        "path": path,
        "modules": len(doc.get("modulesp", ())),
        "assignments": len(assign_ops),
        "gen_vars": len(gen_vars),
        "control": dict(control.most_common()),
        "dtype_names": dict(dtype_names.most_common()),
        "op_summary": op_summary(raw_ops),
        "assign_op_hist": hist(assign_ops, SIZE_BUCKETS),
        "assign_op_pct": pctl(assign_ops),
        "assign_support_hist": hist(assign_support, SIZE_BUCKETS),
        "assign_support_pct": pctl(assign_support),
        "width_hist": hist(assign_widths, WIDTH_BUCKETS),
        "width_pct": pctl(assign_widths),
        "type_table": len(types),
    }


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gsim-topo")
    ap.add_argument("--gsim-final")
    ap.add_argument("--ast")
    ap.add_argument("--ir")
    ap.add_argument("--ir-pruned")
    ap.add_argument("--eir")
    ap.add_argument("--out-dir", default="bench/results/p13")
    args = ap.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)

    outputs = {}
    if args.gsim_topo:
        outputs["gsim_topo"] = census_gsim(args.gsim_topo)
    if args.gsim_final:
        outputs["gsim_final"] = census_gsim(args.gsim_final)
    if args.ast:
        outputs["ast"] = census_ast(args.ast)
    if args.ir:
        outputs["v1ir"] = census_v1ir(args.ir)
    if args.ir_pruned:
        outputs["v1pruned"] = census_v1ir(args.ir_pruned)
    if args.eir:
        outputs["eir"] = census_eir(args.eir)

    for name, result in outputs.items():
        path = os.path.join(args.out_dir, name + ".json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=1, sort_keys=True)
            handle.write("\n")
        print("wrote", path)

    summary = {"sources": list(outputs)}
    for name, result in outputs.items():
        summary[name] = {
            "count": result.get("ops") or result.get("nodes")
                     or result.get("assignments"),
            "data_ops": result["op_summary"]["data_ops"],
            "computation_ops": result["op_summary"]["computation_ops"],
            "structural_ops": result["op_summary"]["structural_ops"],
            "mux": result["op_summary"]["mux"],
            "eq": result["op_summary"]["eq"],
            "not": result["op_summary"]["not"],
            "slice": result["op_summary"]["slice"],
            "concat": result["op_summary"]["concat"],
            "extend": result["op_summary"]["extend"],
            "max_width": result.get("max_width"),
            "gen_vars": result.get("gen_vars"),
        }
    path = os.path.join(args.out_dir, "summary.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print("wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
