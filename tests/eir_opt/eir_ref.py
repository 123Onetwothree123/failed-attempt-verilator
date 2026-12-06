"""Independent EIR helpers for E3 tests.

This module deliberately implements the flattening and validation rules from
docs/EIR.md without importing E1's generator, so the optimizer and grouper are
tested against the frozen contract even before E1's artifacts exist.
"""

import copy
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from gen import interp, ir as ir_mod  # noqa: E402
from gen import run_synth  # noqa: E402

OUTPUT_DIRS = (
    "/home/abc/gsim-sv-proto-s2e1/out/eir/fixtures",
    "/home/abc/gsim-sv-proto-s2e1/out/eir",
)


def load(path):
    with open(path, "r") as f:
        return json.load(f)


def save(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True)
        f.write("\n")


def tree_ops(tree):
    if not isinstance(tree, dict) or "op" not in tree:
        return 0
    return 1 + sum(tree_ops(a) for a in tree.get("args", ()))


def tree_depth(tree):
    if not isinstance(tree, dict) or "op" not in tree:
        return 0
    args = tree.get("args", ())
    if not args:
        return 1
    return 1 + max(tree_depth(a) for a in args)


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


def validate(eir):
    if eir.get("format") != "gsim-sv-eir":
        raise ValueError("bad EIR format")
    if eir.get("version") != 1:
        raise ValueError("bad EIR version")
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    var_by_id = {v["id"]: v for v in eir.get("vars", [])}
    node_by_id = {}
    for idx, node in enumerate(nodes):
        if node["id"] != idx:
            raise ValueError("node ids must be dense and ordered")
        node_by_id[idx] = node
    for idx, sink in enumerate(sinks):
        if sink["id"] != idx:
            raise ValueError("sink ids must be dense and ordered")
    state = {"input", "reg"}
    value_kinds = {"comb", "mem_read"}
    for node in nodes:
        kind = node.get("kind")
        if kind not in state | value_kinds:
            raise ValueError("bad node kind %r" % kind)
        if kind == "input":
            if node.get("expr") is not None:
                raise ValueError("input node has an expression")
        elif node.get("expr") is None:
            raise ValueError("%s node has no expression" % kind)
        if node.get("var") is not None and node["var"] not in var_by_id:
            raise ValueError("node %d bad var" % node["id"])
        if kind == "mem_read":
            mem = node.get("mem")
            if mem is None or var_by_id.get(mem, {}).get("kind") != "mem":
                raise ValueError("mem_read node %d bad mem" % node["id"])
        for leaf in tree_leaves(node.get("expr")):
            other = node_by_id.get(leaf)
            if other is None:
                raise ValueError("node %d references missing node %d"
                                 % (node["id"], leaf))
            if kind == "reg":
                if other["kind"] in value_kinds and leaf >= node["id"]:
                    raise ValueError("reg %d references later value node %d"
                                     % (node["id"], leaf))
            elif other["kind"] in value_kinds and leaf >= node["id"]:
                raise ValueError("node %d references later value node %d"
                                 % (node["id"], leaf))
    for sink in sinks:
        if sink.get("kind") not in ("mem_write", "fwrite", "display",
                                    "finish", "unsupported"):
            raise ValueError("bad sink kind %r" % sink.get("kind"))
        for tree in _sink_trees(sink):
            if tree is None:
                continue
            for leaf in tree_leaves(tree):
                if leaf not in node_by_id:
                    raise ValueError("sink %d references missing node %d"
                                     % (sink["id"], leaf))
                if node_by_id[leaf]["kind"] in value_kinds and leaf >= len(nodes):
                    raise ValueError("sink %d references value node %d"
                                     % (sink["id"], leaf))
    return True


def flatten(eir):
    validate(eir)
    ops = []
    node_val = {}
    vars_ = copy.deepcopy(eir.get("vars", []))

    def new(op):
        op.setdefault("signed", False)
        op["id"] = len(ops)
        ops.append(op)
        return op["id"]

    for node in eir["nodes"]:
        if node["kind"] in ("input", "reg"):
            oid = new({"op": "var", "width": node["width"],
                       "signed": bool(node.get("signed", False)),
                       "args": [], "var": node["var"]})
            if node.get("loc"):
                ops[oid]["loc"] = node["loc"]
            node_val[node["id"]] = oid

    def emit_tree(tree):
        if "node" in tree:
            return node_val[tree["node"]]
        if "const" in tree:
            return new({"op": "const", "width": tree["width"],
                        "signed": bool(tree.get("signed", False)),
                        "args": [], "value": str(int(tree["const"]))})
        op = {"op": tree["op"], "width": tree["width"],
              "signed": bool(tree.get("signed", False)),
              "args": [emit_tree(a) for a in tree.get("args", ())]}
        if "lsb" in tree:
            op["lsb"] = tree["lsb"]
        if "count" in tree:
            op["count"] = tree["count"]
        return new(op)

    for node in eir["nodes"]:
        kind = node["kind"]
        if kind not in ("comb", "mem_read"):
            continue
        root = emit_tree(node["expr"])
        if kind == "mem_read":
            oid = new({"op": "mem_read", "width": node["width"],
                       "signed": bool(node.get("signed", False)),
                       "args": [root], "mem": node["mem"]})
            if node.get("var") is not None:
                ops[oid]["dst"] = node["var"]
        else:
            expr = node["expr"]
            if ("op" in expr and ops[root]["width"] == node["width"]
                    and bool(ops[root].get("signed"))
                    == bool(node.get("signed", False))):
                if node.get("var") is not None:
                    ops[root]["dst"] = node["var"]
                oid = root
            else:
                oid = new({"op": "sext" if node.get("signed") else "zext",
                           "width": node["width"],
                           "signed": bool(node.get("signed", False)),
                           "args": [root]})
                if node.get("var") is not None:
                    ops[oid]["dst"] = node["var"]
        node_val[node["id"]] = oid

    for node in eir["nodes"]:
        if node["kind"] != "reg":
            continue
        root = emit_tree(node["expr"])
        new({"op": "reg_next", "width": node["width"],
             "signed": bool(node.get("signed", False)),
             "args": [root], "reg": node["var"]})

    var_by_id = {v["id"]: v for v in vars_}
    for sink in eir.get("sinks", []):
        kind = sink["kind"]
        if kind == "mem_write":
            mem = sink["mem"]
            width = var_by_id.get(mem, {}).get("width", 1)
            new({"op": "mem_write", "width": width, "signed": False,
                 "args": [emit_tree(sink["addr"]), emit_tree(sink["data"]),
                          emit_tree(sink["enable"])], "mem": mem})
        elif kind in ("fwrite", "display"):
            op = {"op": kind, "width": 1, "signed": False, "args": [],
                  "format": sink.get("format", ""),
                  "fmt_args": [emit_tree(a) for a in sink.get("args", ())]}
            if sink.get("fd") is not None:
                op["fd"] = sink["fd"]
            if sink.get("enable") is not None:
                op["enable"] = emit_tree(sink["enable"])
            new(op)
        elif kind == "finish":
            new({"op": "finish", "width": 1, "signed": False, "args": []})
        else:
            new({"op": "unsupported", "width": 1, "signed": False,
                 "args": [], "reason": sink.get("reason", "")})

    drivers = [{"var": op["dst"], "op": op["id"]}
               for op in ops if op.get("dst") is not None]
    drivers.sort(key=lambda d: d["var"])
    regs = sum(1 for v in vars_ if v.get("kind") == "reg")
    mems = sum(1 for v in vars_ if v.get("kind") == "mem")
    result = {
        "format": "gsim-sv-ir",
        "version": 1,
        "design": eir.get("design", "top"),
        "clock": eir.get("clock", "clock"),
        "reset": eir.get("reset", "reset"),
        "reset_active_high": bool(eir.get("reset_active_high", True)),
        "vars": vars_,
        "ops": ops,
        "drivers": drivers,
        "outputs": list(eir.get("outputs", [])),
        "stats": {
            "n_vars": len(vars_),
            "n_ops": len(ops),
            "n_regs": regs,
            "n_mems": mems,
            "max_width": max((o["width"] for o in ops), default=0),
            "unsupported": [o["reason"] for o in ops
                            if o["op"] == "unsupported"],
        },
    }
    from gen.opt import util
    util.validate(result)
    return result


def trace(ir_dict, actions):
    ir = ir_mod.IR(ir_dict)
    it = interp.Interp(ir)
    out_buf = StringIO()
    err_buf = StringIO()
    lines = []
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        for kind, var, value in actions:
            if kind == "set":
                it.set_input(var.id, value)
            elif kind == "step":
                it.step()
            else:
                parts = ["cycle %d" % it.cycle]
                for vid in ir.outputs:
                    v = ir.var(vid)
                    parts.append("%s=%s" % (
                        v.name, run_synth._trace_value(it.read_output(vid),
                                                       v.width)))
                parts.append("finished=%d" % (1 if it.finished else 0))
                lines.append(" ".join(parts))
    regs = {ir.var(k).name: v for k, v in it.regs.items()}
    mems = {ir.var(k).name: list(v) for k, v in it.mems.items()}
    return (lines, out_buf.getvalue(), err_buf.getvalue(), regs, mems)


def compare_eir(tag, eir_a, eir_b, cycles=30, seeds=(1, 2), hold=0):
    flat_a = flatten(eir_a)
    flat_b = flatten(eir_b)
    ir_a = ir_mod.IR(flat_a)
    ok = True
    for seed in seeds:
        actions = run_synth._plan(ir_a, cycles, seed, hold)
        ta = trace(flat_a, actions)
        tb = trace(flat_b, actions)
        names = ("trace", "stdout", "stderr", "regs", "mems")
        for name, a, b in zip(names, ta, tb):
            if a != b:
                ok = False
                print("FAIL %s %s seed=%d" % (tag, name, seed))
                if name == "trace":
                    for i in range(max(len(a), len(b))):
                        x = a[i] if i < len(a) else "<missing>"
                        y = b[i] if i < len(b) else "<missing>"
                        if x != y:
                            print("  line %d\n   a: %s\n   b: %s"
                                  % (i, x, y))
                            break
                break
        if not ok:
            break
    return ok


def census(eir):
    nodes = eir.get("nodes", [])
    sinks = eir.get("sinks", [])
    f_tree = 0
    f_wrap = 0
    sizes = []
    depths = []
    buckets = {"1": 0, "2-4": 0, "5-8": 0, "9-16": 0, "17-32": 0, ">32": 0}
    for node in nodes:
        kind = node.get("kind")
        ops = tree_ops(node.get("expr"))
        f_tree += ops
        if kind in ("reg", "mem_read"):
            f_wrap += 1
        if kind != "input":
            sizes.append(ops)
            depth = tree_depth(node.get("expr"))
            depths.append(depth)
            if ops <= 1:
                buckets["1"] += 1
            elif ops <= 4:
                buckets["2-4"] += 1
            elif ops <= 8:
                buckets["5-8"] += 1
            elif ops <= 16:
                buckets["9-16"] += 1
            elif ops <= 32:
                buckets["17-32"] += 1
            else:
                buckets[">32"] += 1
    for sink in sinks:
        ops = sum(tree_ops(t) for t in _sink_trees(sink) if t is not None)
        f_tree += ops
        if sink.get("kind") in ("mem_write", "fwrite", "display"):
            f_wrap += 1
        sizes.append(ops)
        depths.append(max([tree_depth(t) for t in _sink_trees(sink)
                           if t is not None] or [0]))
    kinds = {}
    for node in nodes:
        kinds[node.get("kind")] = kinds.get(node.get("kind"), 0) + 1
    return {
        "F_tree": f_tree,
        "F": f_tree + f_wrap,
        "M": len(nodes) + len(sinks),
        "M_comb": kinds.get("comb", 0) + kinds.get("mem_read", 0),
        "M_state": kinds.get("input", 0) + kinds.get("reg", 0),
        "M_input": kinds.get("input", 0),
        "M_reg": kinds.get("reg", 0),
        "M_mem_read": kinds.get("mem_read", 0),
        "M_sink": len(sinks),
        "R": kinds.get("reg", 0),
        "tree_size_max": max(sizes) if sizes else 0,
        "tree_depth_max": max(depths) if depths else 0,
        "tree_size_hist": buckets,
    }
