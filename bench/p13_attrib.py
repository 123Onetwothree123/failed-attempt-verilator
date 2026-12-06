#!/usr/bin/env python3
"""P13 attribution: where do the extra Verilator-side operators come from?

Answers three questions on the NPC design:

  * how much of the v1-IR mux/eq population is control lowering
    (a mux whose select is an equality against a case value)?
  * how much is tied to Chisel ``_GEN_*`` temporaries?
  * what survives EIR fusion and GSIM's own optimizer?

Read-only.  Usage:
  python3 bench/p13_attrib.py --ir ... --eir ... --gsim-topo ... --out ...
"""

import argparse
import collections
import json


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def bucket(width):
    if width <= 1:
        return "1"
    if width <= 8:
        return "2-8"
    if width <= 32:
        return "9-32"
    if width <= 64:
        return "33-64"
    return ">64"


def v1_attrib(doc):
    ops = doc["ops"]
    by_id = {op["id"]: op for op in ops}
    vars_ = {var["id"]: var for var in doc["vars"]}
    mux_cond = collections.Counter()
    mux_width = collections.Counter()
    mux_uses_gen = 0
    eq_const = 0
    gen_vars = {var["id"] for var in doc["vars"]
                if var["kind"] == "wire" and "_GEN_" in var["name"]}

    def cond_class(arg_id, depth=0):
        """Classify the select of a mux, looking through aliases."""
        op = by_id.get(arg_id)
        if op is None or depth > 4:
            return "?"
        if op["op"] == "var":
            var = vars_.get(op.get("var"))
            if var is not None and "_GEN_" in var["name"]:
                return "_GEN_var"
            return "var"
        if op["op"] == "eq":
            return "eq"
        if op["op"] in ("and", "or", "not", "redor", "redand", "ne"):
            return op["op"]
        return op["op"]

    for op in ops:
        if op["op"] != "mux":
            continue
        args = op.get("args", ())
        mux_width[bucket(op.get("width", 0))] += 1
        cls = cond_class(args[0]) if args else "?"
        mux_cond[cls] += 1
        # direct _GEN_ reference anywhere in the mux operands
        if any(by_id.get(arg, {}).get("op") == "var"
               and by_id[arg].get("var") in gen_vars for arg in args):
            mux_uses_gen += 1
        if args:
            cond = by_id.get(args[0])
            if cond is not None and cond["op"] == "eq":
                if any(by_id.get(arg, {}).get("op") == "const"
                       for arg in cond.get("args", ())):
                    eq_const += 1

    gen_var_reads = collections.Counter()
    for op in ops:
        if op["op"] == "var" and op.get("var") in gen_vars:
            gen_var_reads[op["var"]] += 1

    return {
        "regs": sum(1 for v in doc["vars"] if v["kind"] == "reg"),
        "gen_wire_vars": len(gen_vars),
        "gen_var_read_ops": sum(gen_var_reads.values()),
        "gen_vars_unread": len(gen_vars) - len(gen_var_reads),
        "mux": sum(mux_width.values()),
        "mux_cond": dict(mux_cond.most_common()),
        "mux_width": dict(mux_width.most_common()),
        "mux_uses_gen": mux_uses_gen,
        "mux_cond_eq": mux_cond.get("eq", 0),
        "mux_cond_eq_const": eq_const,
        "eq_total": sum(1 for op in ops if op["op"] == "eq"),
        "not_total": sum(1 for op in ops if op["op"] == "not"),
    }


def eir_attrib(doc):
    nodes = doc["nodes"]
    by_id = {node["id"]: node for node in nodes}
    vars_ = {var["id"]: var for var in doc["vars"]}
    gen_vars = {var["id"] for var in doc["vars"]
                if "_GEN_" in var["name"]}
    mux_cond = collections.Counter()
    mux_width = collections.Counter()
    mux_uses_gen = 0
    eq_const = 0

    def iter_tree(tree):
        stack = [tree]
        while stack:
            cur = stack.pop()
            yield cur
            if "op" in cur:
                stack.extend(reversed(cur.get("args", ())))

    for node in nodes:
        tree = node.get("expr")
        if tree is None:
            continue
        for cur in iter_tree(tree):
            if cur.get("op") != "mux":
                continue
            mux_width[bucket(cur.get("width", 0))] += 1
            cond = cur["args"][0]
            if "node" in cond:
                n = by_id.get(cond["node"])
                var = vars_.get(n.get("var")) if n else None
                if var is not None and "_GEN_" in var["name"]:
                    mux_cond["_GEN_var"] += 1
                    mux_uses_gen += 1
                elif n is not None and n.get("expr") is not None:
                    mux_cond["comb:" + n["expr"].get("op", "?")] += 1
                    if n["expr"].get("op") == "eq":
                        inner = n["expr"]
                        if any("const" in arg for arg in inner.get("args", ())):
                            eq_const += 1
                else:
                    mux_cond["node"] += 1
            else:
                mux_cond[cond.get("op", "const")] += 1
                if cond.get("op") == "eq" and any(
                        "const" in arg for arg in cond.get("args", ())):
                    eq_const += 1

    return {
        "reg_nodes": sum(1 for n in nodes if n["kind"] == "reg"),
        "gen_vars": len(gen_vars),
        "mux": sum(mux_width.values()),
        "mux_cond": dict(mux_cond.most_common()),
        "mux_width": dict(mux_width.most_common()),
        "mux_uses_gen": mux_uses_gen,
        "mux_cond_eq": mux_cond.get("eq", 0),
        "mux_cond_eq_const": eq_const,
    }


def gsim_attrib(doc, source):
    nodes = doc["nodes"]
    op_counts = collections.Counter()
    name_hits = collections.Counter()
    when_ops = 0
    for node in nodes:
        name = node["name"]
        for token in ("_GEN_", "WHEN", "$when", "T_"):
            if token in name:
                name_hits[token] += 1
        for tree in node.get("assignTrees") or []:
            root = tree["nodes"][tree["root"]]
            op_counts[root["op"]] += 1
            if root["op"] in ("OP_MUX", "OP_WHEN"):
                when_ops += 1
    return {
        "source": source,
        "nodes": len(nodes),
        "edges": len(doc["edges"]),
        "name_tokens": dict(name_hits.most_common()),
        "mux_like_ops": when_ops,
        "mux": op_counts.get("OP_MUX", 0),
        "when": op_counts.get("OP_WHEN", 0),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ir", required=True)
    ap.add_argument("--ir-pruned")
    ap.add_argument("--eir", required=True)
    ap.add_argument("--gsim-topo", required=True)
    ap.add_argument("--out", default="bench/results/p13/attrib.json")
    args = ap.parse_args(argv)

    out = {
        "v1ir": v1_attrib(load(args.ir)),
        "eir": eir_attrib(load(args.eir)),
        "gsim_topo": gsim_attrib(load(args.gsim_topo), "gsim_topo"),
    }
    if args.ir_pruned:
        out["v1pruned"] = v1_attrib(load(args.ir_pruned))
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
