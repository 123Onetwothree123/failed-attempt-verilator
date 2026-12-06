"""Build an EIR from a v1 IR.

The builder materializes state reads, register next-state roots, memory reads,
harness-visible output drivers and cost-selected shared values.  Every other
pure op is fused into the expression tree of its single consumer, or recomputed
when the selected policy says duplication is cheaper than a node.
"""

import argparse
import copy
import json
import os
import sys

from .. import ir as ir_mod
from . import schema


SOURCE_OPS = frozenset(("const", "var", "mem_read", "reg_next"))
SINK_OPS = frozenset(schema.SINK_KINDS)
NON_VALUE_OPS = frozenset(SINK_OPS | {"reg_next"})

CHEAP_OPS = frozenset((
    "not", "neg", "lognot", "redand", "redor", "redxor",
    "sext", "zext", "slice", "replicate",
    "and", "or", "xor", "eq", "ne", "lt", "le", "gt", "ge",
    "logand", "logor", "mux", "concat", "add", "sub",
))

POLICIES = ("none", "cheap", "cost")

DEFAULT_PARAMS = {
    "cheap_max_fanout": 3,
    "cheap_max_size": 2,
    "cost_budget": 6,
    "cost_max_fanout": 8,
}


def is_pure(op):
    """Return true for a v1 op that can live inside an EIR expression tree."""
    return op.op not in SOURCE_OPS and op.op not in NON_VALUE_OPS


def _arg_ids(op):
    args = list(op.args)
    args.extend(op.fmt_args)
    if op.enable is not None:
        args.append(op.enable)
    return args


def _use_counts(ops):
    uses = {}
    for op in ops:
        for arg in _arg_ids(op):
            uses[arg] = uses.get(arg, 0) + 1
    return uses


def _invalid(reason):
    raise ValueError(reason)


def _parse_extract(text):
    if not text:
        return set()
    out = set()
    for piece in text.split(","):
        piece = piece.strip()
        if piece:
            out.add(int(piece, 0))
    return out


def _policy_decision(policy, op, uses, size, params):
    if uses <= 1:
        return True
    if policy == "none":
        return False
    if policy == "cheap":
        if uses > params["cheap_max_fanout"]:
            return False
        if size > params["cheap_max_size"]:
            return False
        return op.op in CHEAP_OPS
    if uses > params["cost_max_fanout"]:
        return False
    if size > params["max_expr_ops"]:
        return False
    return (uses - 1) * size <= params["cost_budget"]


def _assign_nodes(ir, materialized, driver_vars_of_op):
    inputs = sorted((v for v in ir.vars if v.kind == "input"),
                    key=lambda v: v.id)
    roots = []
    for op in ir.ops:
        if op.op == "mem_read":
            roots.append((op.id, "mem_read", op))
        elif op.op == "reg_next":
            roots.append((op.id, "reg", op))
        elif is_pure(op) and op.id in materialized:
            roots.append((op.id, "comb", op))
    roots.sort(key=lambda item: item[0])

    nodes = []
    node_of_var = {}
    node_of_op = {}
    root_op = {}
    for var in inputs:
        nid = len(nodes)
        nodes.append({
            "id": nid, "kind": "input", "width": var.width,
            "signed": var.signed, "var": var.id, "mem": None, "expr": None,
        })
        node_of_var[var.id] = nid
    for op_id, kind, op in roots:
        nid = len(nodes)
        if kind == "reg":
            var_id = op.reg
        else:
            driven = driver_vars_of_op.get(op_id, ())
            if op.dst is not None and op.dst in driven:
                var_id = op.dst
            elif len(driven) == 1:
                var_id = driven[0]
            else:
                var_id = op.dst
        entry = {
            "id": nid, "kind": kind,
            "width": op.width, "signed": op.signed,
            "var": var_id,
            "mem": op.mem if kind == "mem_read" else None,
            "expr": None,
        }
        if op.loc:
            entry["loc"] = op.loc
        nodes.append(entry)
        node_of_op[op_id] = nid
        root_op[nid] = op
        if kind == "reg":
            node_of_var[op.reg] = nid
    return nodes, node_of_var, node_of_op, root_op


def _add_output_aliases(ir, nodes, node_of_var, node_of_op,
                        driver_of_var):
    aliases = []
    for var in ir.vars:
        if var.kind != "output" or not var.top:
            continue
        op_id = driver_of_var.get(var.id)
        if op_id is None:
            raise ValueError("top output var %d has no driver" % var.id)
        op = ir.op_by_id[op_id]
        if op.op == "var":
            expr = {"node": node_of_var[op.var]}
        elif op.op == "const":
            expr = {"const": str(op.value), "width": op.width,
                    "signed": op.signed}
        else:
            nid = node_of_op.get(op_id)
            if nid is None:
                raise ValueError("driver op %d was not materialized" % op_id)
            if nodes[nid]["var"] == var.id:
                continue
            expr = {"node": nid}
        aliases.append((op_id, var.id, expr))
    aliases.sort(key=lambda item: (item[0], item[1]))
    for op_id, var_id, expr in aliases:
        var = ir.var_by_id[var_id]
        nid = len(nodes)
        nodes.append({
            "id": nid, "kind": "comb", "width": var.width,
            "signed": var.signed, "var": var_id, "mem": None,
            "expr": expr,
        })
    return len(aliases)


def _raw_vars(ir):
    out = []
    for var in ir.vars:
        entry = {
            "id": var.id, "name": var.name, "width": var.width,
            "signed": var.signed, "kind": var.kind, "top": var.top,
        }
        if var.top:
            entry["direction"] = var.direction
        if var.kind == "reg":
            if var.init is not None:
                entry["init"] = var.init
            if var.reset is not None:
                entry["reset"] = copy.deepcopy(var.reset)
        if var.array is not None:
            entry["array"] = copy.deepcopy(var.array)
        out.append(entry)
    return out


def build(ir_or_doc, policy="cost", max_expr_ops=64, extract=None,
          params=None):
    """Build and return an EIR document.

    ``ir_or_doc`` may be a ``gen.ir.IR`` or the raw v1 JSON dictionary; the raw
    form keeps ``vars`` byte-for-byte equivalent to the input.
    """
    if isinstance(ir_or_doc, dict):
        raw_doc = ir_or_doc
        ir = ir_mod.IR(raw_doc)
    else:
        ir = ir_or_doc
        raw_doc = None
    if policy not in POLICIES:
        _invalid("unknown policy %r" % policy)
    if max_expr_ops < 1:
        _invalid("max_expr_ops must be positive")
    extract = set(extract or ())
    settings = dict(DEFAULT_PARAMS)
    settings["max_expr_ops"] = max_expr_ops
    if params:
        settings.update(params)
        settings["max_expr_ops"] = max_expr_ops

    ops = ir.ops
    by_id = ir.op_by_id
    uses = _use_counts(ops)
    top_outputs = {v.id for v in ir.vars
                   if v.kind == "output" and v.top}
    driver_of_var = dict(ir.drivers)
    driver_vars_of_op = {}
    for var_id, op_id in driver_of_var.items():
        driver_vars_of_op.setdefault(op_id, []).append(var_id)
    for var_ids in driver_vars_of_op.values():
        var_ids.sort()

    forced = set()
    for op in ops:
        if not is_pure(op):
            continue
        if op.id in extract:
            forced.add(op.id)
        if uses.get(op.id, 0) == 0:
            forced.add(op.id)
    for var_id in top_outputs:
        op_id = driver_of_var.get(var_id)
        if op_id is None:
            _invalid("top output var %d has no driver" % var_id)
        op = by_id.get(op_id)
        if op is None:
            _invalid("top output var %d has missing driver op" % var_id)
        if is_pure(op):
            forced.add(op_id)
        elif op.op not in ("var", "const", "mem_read"):
            _invalid("top output var %d driver %r is not observable"
                     % (var_id, op.op))
    for op_id in extract:
        op = by_id.get(op_id)
        if op is None or not is_pure(op):
            _invalid("extract op %r is not a pure value op" % op_id)

    materialized = set(forced)
    inline_size = {}
    cap_promoted = set()

    for op in sorted(ops, key=lambda item: item.id):
        if not is_pure(op):
            continue
        contributions = {}
        size = 1
        for arg in op.args:
            arg_op = by_id[arg]
            if is_pure(arg_op) and arg not in materialized:
                contrib = inline_size.get(arg, 0)
                contributions[arg] = contributions.get(arg, 0) + contrib
                size += contrib
        if op.id not in materialized:
            if not _policy_decision(policy, op, uses.get(op.id, 0), size,
                                    settings):
                materialized.add(op.id)
        while size > max_expr_ops:
            best_arg = None
            best_key = None
            for arg, cost in contributions.items():
                if cost <= 0 or arg in materialized:
                    continue
                key = (cost, -arg)
                if best_key is None or key > best_key:
                    best_arg = arg
                    best_key = key
            if best_arg is None:
                break
            materialized.add(best_arg)
            cap_promoted.add(best_arg)
            size -= contributions[best_arg]
            contributions[best_arg] = 0
        inline_size[op.id] = size

    nodes, node_of_var, node_of_op, root_op = _assign_nodes(
        ir, materialized, driver_vars_of_op)
    alias_count = _add_output_aliases(
        ir, nodes, node_of_var, node_of_op, driver_of_var)
    tree_cache = {}

    def value_tree(op_id):
        op = by_id[op_id]
        if op.op == "const":
            return {"const": str(op.value), "width": op.width,
                    "signed": op.signed}
        if op.op == "var":
            return {"node": node_of_var[op.var]}
        if op.op == "mem_read" or op.id in materialized:
            return {"node": node_of_op[op_id]}
        cached = tree_cache.get(op_id)
        if cached is None:
            cached = op_tree(op)
            tree_cache[op_id] = cached
        return cached

    def op_tree(op):
        tree = {"op": op.op, "width": op.width, "signed": op.signed}
        tree["args"] = [value_tree(arg) for arg in op.args]
        if op.lsb is not None:
            tree["lsb"] = op.lsb
        if op.count is not None:
            tree["count"] = op.count
        return tree

    for node in nodes:
        kind = node["kind"]
        if kind == "input" or node["expr"] is not None:
            continue
        op = root_op[node["id"]]
        if kind == "comb":
            node["expr"] = op_tree(op)
        else:
            node["expr"] = value_tree(op.args[0])

    sinks = []
    for op in ops:
        if op.op not in SINK_OPS:
            continue
        sid = len(sinks)
        if op.op == "mem_write":
            sinks.append({
                "id": sid, "kind": "mem_write", "mem": op.mem,
                "addr": value_tree(op.args[0]),
                "data": value_tree(op.args[1]),
                "enable": value_tree(op.args[2]),
            })
        elif op.op == "fwrite":
            sink = {
                "id": sid, "kind": "fwrite", "fd": op.fd,
                "format": op.format,
                "args": [value_tree(arg) for arg in op.fmt_args],
            }
            if op.enable is not None:
                sink["enable"] = value_tree(op.enable)
            sinks.append(sink)
        elif op.op == "display":
            sinks.append({
                "id": sid, "kind": "display", "format": op.format,
                "args": [value_tree(arg) for arg in op.fmt_args],
            })
        elif op.op == "finish":
            sinks.append({"id": sid, "kind": "finish"})
        else:
            sinks.append({"id": sid, "kind": "unsupported",
                          "reason": op.reason or "unsupported"})

    counts = {"const": 0, "var": 0, "reg_next": 0, "mem_read": 0,
              "sink": 0, "pure_node": 0, "pure_inline": 0}
    pure_total = 0
    for op in ops:
        if op.op == "const":
            counts["const"] += 1
        elif op.op == "var":
            counts["var"] += 1
        elif op.op == "reg_next":
            counts["reg_next"] += 1
        elif op.op == "mem_read":
            counts["mem_read"] += 1
        elif op.op in SINK_OPS:
            counts["sink"] += 1
        else:
            pure_total += 1
            if op.id in materialized:
                counts["pure_node"] += 1
            else:
                counts["pure_inline"] += 1
    represented = sum(counts.values())
    if represented != len(ops) or pure_total != (
            counts["pure_node"] + counts["pure_inline"]):
        _invalid("op accounting mismatch")

    tree_count = 0
    for node in nodes:
        if node["expr"] is not None:
            tree_count += schema.tree_op_count(node["expr"])
    for sink in sinks:
        for key in ("addr", "data", "enable"):
            if key in sink:
                tree_count += schema.tree_op_count(sink[key])
        for tree in sink.get("args", ()):
            tree_count += schema.tree_op_count(tree)

    m_comb = sum(1 for n in nodes if n["kind"] in ("comb", "mem_read"))
    m_state = sum(1 for n in nodes if n["kind"] in ("input", "reg"))
    regs = sum(1 for n in nodes if n["kind"] == "reg")
    stats = {
        "policy": policy,
        "max_expr_ops": max_expr_ops,
        "params": dict(sorted(settings.items())),
        "v1_ops": len(ops),
        "v1_pure_ops": pure_total,
        "accounting": counts,
        "represented_ops": represented,
        "cap_promoted": len(cap_promoted),
        "synthetic_outputs": alias_count,
        "extra_inline_instances": tree_count - pure_total,
        "F": tree_count,
        "M": len(nodes) + len(sinks),
        "M_comb": m_comb,
        "M_state": m_state,
        "R": regs,
        "M_sink": len(sinks),
        "nodes": len(nodes),
        "sinks": len(sinks),
    }

    if raw_doc is not None:
        raw_vars = copy.deepcopy(raw_doc["vars"])
    else:
        raw_vars = _raw_vars(ir)

    eir = {
        "format": schema.FORMAT,
        "version": schema.VERSION,
        "design": ir.design,
        "clock": ir.clock,
        "reset": ir.reset,
        "reset_active_high": ir.reset_active_high,
        "vars": raw_vars,
        "nodes": nodes,
        "sinks": sinks,
        "outputs": list(ir.outputs),
        "stats": stats,
    }
    errors = schema.validate(eir)
    if errors:
        _invalid("built EIR is invalid: " + "; ".join(errors[:10]))
    return eir


def load_v1(path):
    """Load a v1 IR JSON document."""
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_eir(path, eir):
    """Validate and write an EIR document, creating parent directories."""
    schema.validate_or_raise(eir)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    schema.save(path, eir)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--policy", choices=POLICIES, default="cost")
    parser.add_argument("--max-expr-ops", type=int, default=64)
    parser.add_argument("--extract", default="")
    parser.add_argument("--cost-budget", type=int)
    parser.add_argument("--cost-max-fanout", type=int)
    parser.add_argument("--cheap-max-fanout", type=int)
    parser.add_argument("--cheap-max-size", type=int)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    doc = load_v1(args.ir)
    params = {}
    if args.cost_budget is not None:
        params["cost_budget"] = args.cost_budget
    if args.cost_max_fanout is not None:
        params["cost_max_fanout"] = args.cost_max_fanout
    if args.cheap_max_fanout is not None:
        params["cheap_max_fanout"] = args.cheap_max_fanout
    if args.cheap_max_size is not None:
        params["cheap_max_size"] = args.cheap_max_size
    eir = build(doc, policy=args.policy, max_expr_ops=args.max_expr_ops,
                extract=_parse_extract(args.extract),
                params=params or None)
    write_eir(args.out, eir)
    if not args.quiet:
        stats = eir["stats"]
        print("EIR %s: F=%d M=%d M_comb=%d M_state=%d R=%d M_sink=%d"
              % (args.out, stats["F"], stats["M"], stats["M_comb"],
                 stats["M_state"], stats["R"], stats["M_sink"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
