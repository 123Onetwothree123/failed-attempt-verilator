"""Lower an EIR document back to a valid v1 IR.

The lowered IR emits one state-read ``var`` op per input/register node, one
value op per ``comb`` node, one ``mem_read`` op per memory-read node, one
``reg_next`` op per register node, and one sink op per EIR sink.  Tree ops are
emitted in postorder before their consumer.  Wire variables whose driver was
fused into a tree are dropped, because the lowered IR only needs drivers for
observable top outputs.
"""

import copy
import json

from ..opt import util
from . import schema


def _is_state(kind):
    return kind in ("input", "reg")


def flatten(eir, validate=True):
    """Return a v1 IR dictionary lowered from ``eir``."""
    schema.validate_or_raise(eir)
    var_by_id = {v["id"]: v for v in eir["vars"]}
    nodes = eir["nodes"]
    node_kind = [n["kind"] for n in nodes]
    node_op = {}
    var_op = {}
    const_op = {}
    ops = []

    def emit(op):
        entry = {"id": len(ops), "op": op["op"], "width": op["width"],
                 "signed": op.get("signed", False), "args": list(op["args"])}
        if entry["op"] == "sext":
            entry["signed"] = True
        for key in ("dst", "var", "reg", "mem", "value", "lsb", "count",
                    "fd", "format", "fmt_args", "reason", "enable", "loc"):
            if key in op:
                entry[key] = op[key]
        ops.append(entry)
        return entry["id"]

    for node in nodes:
        kind = node["kind"]
        if not _is_state(kind):
            continue
        src = copy.deepcopy(var_by_id[node["var"]])
        entry = {
            "id": len(ops), "op": "var", "width": src["width"],
            "signed": src["signed"], "args": [], "var": src["id"],
        }
        if node.get("loc"):
            entry["loc"] = node["loc"]
        ops.append(entry)
        var_op[node["id"]] = entry["id"]

    def emit_tree(tree):
        if "node" in tree:
            nid = tree["node"]
            if _is_state(node_kind[nid]):
                return var_op[nid]
            return node_op[nid]
        if "const" in tree:
            key = (tree["const"], tree["width"],
                   tree.get("signed", False))
            cached = const_op.get(key)
            if cached is None:
                cached = emit({"op": "const", "width": tree["width"],
                               "signed": tree.get("signed", False),
                               "args": [], "value": tree["const"]})
                const_op[key] = cached
            return cached
        args = [emit_tree(arg) for arg in tree["args"]]
        op = {"op": tree["op"], "width": tree["width"],
              "signed": tree.get("signed", False), "args": args}
        if "lsb" in tree:
            op["lsb"] = tree["lsb"]
        if "count" in tree:
            op["count"] = tree["count"]
        return emit(op)

    def emit_identity(tree, width, dst):
        value = emit_tree(tree)
        if "op" in tree:
            ops[value]["dst"] = dst
            return value
        source_width = tree.get("width", width)
        if source_width > width:
            return emit({"op": "slice", "width": width, "signed": False,
                         "args": [value], "lsb": 0, "dst": dst})
        return emit({"op": "zext", "width": width, "signed": False,
                     "args": [value], "dst": dst})

    for node in nodes:
        kind = node["kind"]
        if kind == "input":
            continue
        if kind == "comb":
            expr = node["expr"]
            if "op" in expr:
                oid = emit_tree(expr)
            else:
                oid = emit_identity(expr, node["width"], node["var"])
            if "op" in expr and node.get("var") is not None:
                ops[oid]["dst"] = node["var"]
            node_op[node["id"]] = oid
        elif kind == "mem_read":
            addr = emit_tree(node["expr"])
            entry = {
                "id": len(ops), "op": "mem_read", "width": node["width"],
                "signed": node.get("signed", False), "args": [addr],
                "mem": node["mem"],
            }
            if node.get("var") is not None:
                entry["dst"] = node["var"]
            if node.get("loc"):
                entry["loc"] = node["loc"]
            ops.append(entry)
            node_op[node["id"]] = entry["id"]
        else:
            expr = emit_tree(node["expr"])
            entry = {
                "id": len(ops), "op": "reg_next", "width": node["width"],
                "signed": node.get("signed", False), "args": [expr],
                "reg": node["var"],
            }
            if node.get("loc"):
                entry["loc"] = node["loc"]
            ops.append(entry)

    for sink in eir["sinks"]:
        kind = sink["kind"]
        if kind == "mem_write":
            mem = sink["mem"]
            addr = emit_tree(sink["addr"])
            data = emit_tree(sink["data"])
            enable = emit_tree(sink["enable"])
            ops.append({
                "id": len(ops), "op": "mem_write",
                "width": var_by_id[mem]["width"],
                "signed": var_by_id[mem]["signed"], "args": [
                    addr, data, enable],
                "mem": mem,
            })
        elif kind == "fwrite":
            fmt_args = [emit_tree(arg) for arg in sink["args"]]
            entry = {
                "id": len(ops), "op": "fwrite", "width": 1, "signed": False,
                "args": [], "fd": sink["fd"], "format": sink["format"],
                "fmt_args": fmt_args,
            }
            if sink.get("enable") is not None:
                entry["enable"] = emit_tree(sink["enable"])
            ops.append(entry)
        elif kind == "display":
            fmt_args = [emit_tree(arg) for arg in sink["args"]]
            ops.append({
                "id": len(ops), "op": "display", "width": 1, "signed": False,
                "args": [], "format": sink["format"],
                "fmt_args": fmt_args,
            })
        elif kind == "finish":
            ops.append({"id": len(ops), "op": "finish", "width": 1,
                        "signed": False, "args": []})
        else:
            ops.append({"id": len(ops), "op": "unsupported", "width": 1,
                        "signed": False, "args": [],
                        "reason": sink.get("reason", "unsupported")})

    drivers = {}
    for op in ops:
        dst = op.get("dst")
        if dst is None:
            continue
        if dst in drivers:
            raise ValueError("duplicate driver for var %d" % dst)
        drivers[dst] = op["id"]

    referenced = set()
    for op in ops:
        for key in ("var", "dst", "reg", "mem"):
            if op.get(key) is not None:
                referenced.add(op[key])
    referenced.update(eir["outputs"])

    keep = []
    for var in eir["vars"]:
        vid = var["id"]
        if vid not in referenced:
            continue
        if var["kind"] in ("wire", "output") and vid not in drivers:
            if var.get("top"):
                raise ValueError("top output var %d lost its driver" % vid)
            continue
        keep.append(var)

    vrenum = {}
    for index, var in enumerate(keep):
        vrenum[var["id"]] = index
    out_vars = []
    for index, var in enumerate(keep):
        entry = copy.deepcopy(var)
        entry["id"] = index
        entry.setdefault("top", False)
        entry.setdefault("signed", False)
        out_vars.append(entry)
    for op in ops:
        for key in ("var", "dst", "reg", "mem"):
            if op.get(key) is not None:
                op[key] = vrenum[op[key]]
    outputs = [vrenum[vid] for vid in eir["outputs"]]

    hist = {}
    for op in ops:
        hist[op["op"]] = hist.get(op["op"], 0) + 1
    regs = sum(1 for v in out_vars if v["kind"] == "reg")
    mems = sum(1 for v in out_vars if v["kind"] == "mem")
    doc = {
        "format": "gsim-sv-ir",
        "version": 1,
        "design": eir["design"],
        "clock": eir["clock"],
        "reset": eir["reset"],
        "reset_active_high": eir["reset_active_high"],
        "vars": out_vars,
        "ops": ops,
        "drivers": [{"var": vid, "op": drivers[vid]}
                    for vid in sorted(drivers)],
        "outputs": outputs,
        "stats": {
            "n_vars": len(out_vars),
            "n_ops": len(ops),
            "n_regs": regs,
            "n_mems": mems,
            "max_width": max((o["width"] for o in ops), default=1),
            "op_hist": dict(sorted(hist.items())),
        },
    }
    drivers = {}
    for op in ops:
        if op.get("dst") is not None:
            drivers[op["dst"]] = op["id"]
    doc["drivers"] = [{"var": vid, "op": drivers[vid]}
                      for vid in sorted(drivers)]
    if validate:
        from ir import validate as v1_validate
        errors = v1_validate.validate(doc, allow_unsupported=True)
        if errors:
            raise ValueError("lowered IR is invalid: " + "; ".join(errors[:20]))
        util.validate(doc)
    return doc


def load(path):
    """Load an EIR document."""
    return schema.load(path)


def write(path, eir):
    """Lower ``eir`` and write the v1 IR to ``path``."""
    doc = flatten(eir)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, separators=(",", ":"))
        handle.write("\n")
    return doc


def main(argv=None):
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    eir = schema.load(args.eir)
    doc = write(args.out, eir)
    if not args.quiet:
        print("v1 IR %s: %d ops, %d vars, %d drivers"
              % (args.out, len(doc["ops"]), len(doc["vars"]),
                 len(doc["drivers"])))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
