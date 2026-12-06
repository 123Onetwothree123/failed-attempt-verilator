"""EIR schema, expression-tree walkers, and structural validator.

The frozen interface is ``docs/EIR.md``.  This module owns loading, saving,
deterministic serialization, tree traversal, tree metrics, and the complete
structural validity rules used by the builder, flattener, census, tests, and
downstream Stage 2 workstreams.
"""

import json

FORMAT = "gsim-sv-eir"
VERSION = 1

NODE_KINDS = ("input", "reg", "comb", "mem_read")
SINK_KINDS = ("mem_write", "fwrite", "display", "finish", "unsupported")

PURE_OPS = frozenset((
    "not", "neg", "lognot", "redand", "redor", "redxor",
    "sext", "zext", "slice", "replicate",
    "and", "or", "xor", "add", "sub", "mul", "div", "mod",
    "shl", "shr", "sar", "eq", "ne", "lt", "le", "gt", "ge",
    "logand", "logor", "mux", "concat",
))

ARITY = {
    "not": 1, "neg": 1, "lognot": 1,
    "redand": 1, "redor": 1, "redxor": 1,
    "sext": 1, "zext": 1, "slice": 1, "replicate": 1,
    "and": 2, "or": 2, "xor": 2,
    "add": 2, "sub": 2, "mul": 2, "div": 2, "mod": 2,
    "shl": 2, "shr": 2, "sar": 2,
    "eq": 2, "ne": 2, "lt": 2, "le": 2, "gt": 2, "ge": 2,
    "logand": 2, "logor": 2,
    "mux": 3,
}

COMPARE = frozenset((
    "eq", "ne", "lt", "le", "gt", "ge", "logand", "logor", "lognot",
    "redand", "redor", "redxor",
))

STATE_KINDS = frozenset(("input", "reg"))

TREE_KEYS = frozenset(("node", "const", "op"))


def load(path):
    """Load an EIR document from ``path``."""
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def loads(text):
    """Parse an EIR document from ``text``."""
    return json.loads(text)


def dumps(eir):
    """Serialize an EIR document deterministically (compact, newline)."""
    return json.dumps(eir, separators=(",", ":"), ensure_ascii=True) + "\n"


def save(path, eir):
    """Write an EIR document deterministically to ``path``."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(dumps(eir))


def is_tree_leaf(tree):
    """Return true for a ``node`` or ``const`` leaf."""
    return "node" in tree or "const" in tree


def iter_tree(tree):
    """Yield every tree object in preorder, including the root."""
    stack = [tree]
    while stack:
        cur = stack.pop()
        yield cur
        if "op" in cur:
            stack.extend(reversed(cur.get("args", ())))


def tree_node_refs(tree):
    """Return the node ids referenced by leaves, in preorder occurrence order."""
    out = []
    for cur in iter_tree(tree):
        if "node" in cur:
            out.append(cur["node"])
    return out


def tree_consts(tree):
    """Return the constant leaves, in preorder occurrence order."""
    return [cur for cur in iter_tree(tree) if "const" in cur]


def tree_op_count(tree):
    """Return the number of primitive op nodes (const/node leaves excluded)."""
    return sum(1 for cur in iter_tree(tree) if "op" in cur)


def tree_depth(tree):
    """Return tree depth; leaves are depth 0, an op is one plus max arg depth."""
    if "op" not in tree:
        return 0
    args = tree.get("args", ())
    if not args:
        return 1
    return 1 + max(tree_depth(arg) for arg in args)


def tree_ops(tree):
    """Return the primitive op objects, in preorder."""
    return [cur for cur in iter_tree(tree) if "op" in cur]


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_dec(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        number = int(value, 10)
    except ValueError:
        return False
    return number >= 0


def _expr_arity_ok(name, args):
    if name == "concat":
        return len(args) >= 1
    return len(args) == ARITY.get(name)


def _validate_tree(tree, path, node_kinds, node_widths, check_order, errors):
    if not isinstance(tree, dict):
        errors.append("%s: tree is not an object" % path)
        return None
    present = [key for key in ("node", "const", "op") if key in tree]
    if len(present) != 1:
        errors.append("%s: tree must have exactly one of node/const/op" % path)
        return None
    kind = present[0]

    if kind == "node":
        nid = tree["node"]
        if not _is_int(nid) or nid < 0 or nid >= len(node_kinds):
            errors.append("%s: bad node reference %r" % (path, nid))
            return None
        if check_order is not None and node_kinds[nid] not in STATE_KINDS:
            if nid >= check_order:
                errors.append("%s: non-topological node reference %d"
                              % (path, nid))
        return node_widths[nid]

    if kind == "const":
        width = tree.get("width")
        signed = tree.get("signed", False)
        if not _is_int(width) or width < 1:
            errors.append("%s: const bad width %r" % (path, width))
        if not isinstance(signed, bool):
            errors.append("%s: const signed is not bool" % path)
        if not _is_dec(tree.get("const")):
            errors.append("%s: const bad value %r" % (path, tree.get("const")))
        return width if _is_int(width) else None

    name = tree.get("op")
    if name not in PURE_OPS:
        errors.append("%s: unknown tree op %r" % (path, name))
        return None
    width = tree.get("width")
    signed = tree.get("signed", False)
    if not _is_int(width) or width < 1:
        errors.append("%s: op bad width %r" % (path, width))
    if not isinstance(signed, bool):
        errors.append("%s: op signed is not bool" % path)
    args = tree.get("args")
    if not isinstance(args, list):
        errors.append("%s: op args is not a list" % path)
        return None
    if not _expr_arity_ok(name, args):
        errors.append("%s: op %s bad arity %d" % (path, name, len(args)))
        return width if _is_int(width) else None
    arg_widths = []
    for index, arg in enumerate(args):
        arg_widths.append(_validate_tree(
            arg, "%s.args[%d]" % (path, index), node_kinds, node_widths,
            check_order, errors))
    if name == "concat":
        if all(_is_int(w) for w in arg_widths) and _is_int(width):
            if sum(arg_widths) != width:
                errors.append("%s: concat width %d != %d"
                              % (path, width, sum(arg_widths)))
    elif name == "replicate":
        count = tree.get("count")
        if not _is_int(count) or count < 1:
            errors.append("%s: replicate bad count %r" % (path, count))
        elif _is_int(arg_widths[0]) and _is_int(width):
            if arg_widths[0] * count != width:
                errors.append("%s: replicate width mismatch" % path)
    elif name == "slice":
        lsb = tree.get("lsb")
        if not _is_int(lsb) or lsb < 0:
            errors.append("%s: slice bad lsb %r" % (path, lsb))
    elif name in ("sext", "zext"):
        if _is_int(arg_widths[0]) and _is_int(width):
            if arg_widths[0] > width:
                errors.append("%s: %s shrinks width" % (path, name))
    elif name == "mux":
        if _is_int(arg_widths[0]) and arg_widths[0] != 1:
            errors.append("%s: mux condition is not 1 bit" % path)
    if name in COMPARE and _is_int(width) and width != 1:
        errors.append("%s: compare result width %d != 1" % (path, width))
    return width if _is_int(width) else None


def _validate_vars(vars_, errors):
    if not isinstance(vars_, list):
        errors.append("vars: not a list")
        return {}, set(), set()
    by_id = {}
    names = set()
    top = set()
    for index, var in enumerate(vars_):
        if not isinstance(var, dict):
            errors.append("vars[%d]: not an object" % index)
            continue
        vid = var.get("id")
        if vid != index:
            errors.append("vars[%d]: id is %r" % (index, vid))
        if not _is_int(vid):
            continue
        if vid in by_id:
            errors.append("vars[%d]: duplicate id" % index)
        by_id[vid] = var
        name = var.get("name")
        if not isinstance(name, str) or not name:
            errors.append("vars[%d]: bad name" % index)
        elif name in names:
            errors.append("vars[%d]: duplicate name %r" % (index, name))
        else:
            names.add(name)
        width = var.get("width")
        if not _is_int(width) or width < 1:
            errors.append("vars[%d]: bad width %r" % (index, width))
        if not isinstance(var.get("signed", False), bool):
            errors.append("vars[%d]: signed is not bool" % index)
        if var.get("kind") not in ("input", "output", "wire", "reg", "mem"):
            errors.append("vars[%d]: bad kind %r" % (index, var.get("kind")))
        if not isinstance(var.get("top", False), bool):
            errors.append("vars[%d]: top is not bool" % index)
        if var.get("top"):
            top.add(vid)
        if var.get("kind") == "mem":
            array = var.get("array")
            if not isinstance(array, dict) or not _is_int(array.get("depth")):
                errors.append("vars[%d]: bad memory array" % index)
            elif array["depth"] < 1:
                errors.append("vars[%d]: bad memory depth" % index)
    return by_id, top, names


def _sink_errors(sink, path, var_by_id, node_kinds, node_widths, errors):
    kind = sink.get("kind")
    if kind not in SINK_KINDS:
        errors.append("%s: bad sink kind %r" % (path, kind))
        return
    sid = sink.get("id")
    if not _is_int(sid):
        errors.append("%s: bad sink id %r" % (path, sid))
    if kind == "mem_write":
        mem = sink.get("mem")
        var = var_by_id.get(mem)
        if not var or var.get("kind") != "mem":
            errors.append("%s: bad mem_write mem %r" % (path, mem))
        for key in ("addr", "data", "enable"):
            if key not in sink:
                errors.append("%s: mem_write missing %s" % (path, key))
                continue
            _validate_tree(sink[key], "%s.%s" % (path, key), node_kinds,
                           node_widths, None, errors)
    elif kind in ("fwrite", "display"):
        if kind == "fwrite" and not _is_int(sink.get("fd")):
            errors.append("%s: bad fwrite fd" % path)
        if not isinstance(sink.get("format"), str):
            errors.append("%s: bad format" % path)
        args = sink.get("args")
        if not isinstance(args, list):
            errors.append("%s: bad sink args" % path)
        else:
            for index, arg in enumerate(args):
                _validate_tree(arg, "%s.args[%d]" % (path, index), node_kinds,
                               node_widths, None, errors)
        if "enable" in sink and sink["enable"] is not None:
            width = _validate_tree(sink["enable"], "%s.enable" % path,
                                   node_kinds, node_widths, None, errors)
            if _is_int(width) and width != 1:
                errors.append("%s: enable is not 1 bit" % path)
    elif kind == "finish":
        pass
    elif kind == "unsupported":
        if not isinstance(sink.get("reason"), str) or not sink["reason"]:
            errors.append("%s: bad unsupported reason" % path)


def validate(eir):
    """Return a list of structural errors for an EIR document (empty is valid)."""
    errors = []
    if not isinstance(eir, dict):
        return ["eir: not an object"]
    if eir.get("format") != FORMAT:
        errors.append("format: expected %r" % FORMAT)
    if eir.get("version") != VERSION:
        errors.append("version: expected %d" % VERSION)
    for key in ("design", "clock", "reset"):
        if not isinstance(eir.get(key), str) or not eir.get(key):
            errors.append("%s: missing or not a string" % key)
    if not isinstance(eir.get("reset_active_high"), bool):
        errors.append("reset_active_high: not bool")
    if not isinstance(eir.get("stats"), dict):
        errors.append("stats: not an object")

    var_by_id, top_vars, _names = _validate_vars(eir.get("vars"), errors)
    clock = eir.get("clock")
    reset = eir.get("reset")
    by_name = {var.get("name"): var for var in var_by_id.values()}
    for label, name in (("clock", clock), ("reset", reset)):
        var = by_name.get(name)
        if var is None:
            errors.append("%s: name %r not found" % (label, name))
        elif var.get("kind") != "input":
            errors.append("%s: %r is not an input" % (label, name))

    nodes = eir.get("nodes")
    if not isinstance(nodes, list):
        errors.append("nodes: not a list")
        nodes = []
    sinks = eir.get("sinks")
    if not isinstance(sinks, list):
        errors.append("sinks: not a list")
        sinks = []

    node_kinds = [None] * len(nodes)
    node_widths = [1] * len(nodes)
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        if node.get("id") != index:
            continue
        kind = node.get("kind")
        if kind in NODE_KINDS:
            node_kinds[index] = kind
        width = node.get("width")
        if _is_int(width) and width >= 1:
            node_widths[index] = width
    for index, node in enumerate(nodes):
        path = "nodes[%d]" % index
        if not isinstance(node, dict):
            errors.append("%s: not an object" % path)
            continue
        nid = node.get("id")
        if nid != index:
            errors.append("%s: id is %r" % (path, nid))
        kind = node.get("kind")
        if kind not in NODE_KINDS:
            errors.append("%s: bad kind %r" % (path, kind))
            continue
        width = node.get("width")
        if not _is_int(width) or width < 1:
            errors.append("%s: bad width %r" % (path, width))
        if not isinstance(node.get("signed"), bool):
            errors.append("%s: signed is not bool" % path)
        var_id = node.get("var")
        var = var_by_id.get(var_id) if _is_int(var_id) else None
        if var_id is not None and var is None:
            errors.append("%s: bad var %r" % (path, var_id))
        if kind == "input":
            if not var or var.get("kind") != "input":
                errors.append("%s: input var is not an input" % path)
            elif width != var.get("width"):
                errors.append("%s: input width mismatch" % path)
            if node.get("expr") is not None:
                errors.append("%s: input expr is not null" % path)
        elif kind == "reg":
            if not var or var.get("kind") != "reg":
                errors.append("%s: reg var is not a reg" % path)
            elif width != var.get("width"):
                errors.append("%s: reg width mismatch" % path)
            if node.get("expr") is None:
                errors.append("%s: reg expr is null" % path)
            else:
                _validate_tree(node["expr"], path + ".expr", node_kinds,
                               node_widths, index, errors)
        elif kind == "comb":
            if var is not None and var.get("kind") not in ("wire", "output"):
                errors.append("%s: comb var not wire/output" % path)
            if var is not None and width != var.get("width"):
                errors.append("%s: comb driver width mismatch" % path)
            if node.get("expr") is None:
                errors.append("%s: comb expr is null" % path)
            else:
                _validate_tree(node["expr"], path + ".expr", node_kinds,
                               node_widths, index, errors)
        elif kind == "mem_read":
            mem = node.get("mem")
            mem_var = var_by_id.get(mem) if _is_int(mem) else None
            if not mem_var or mem_var.get("kind") != "mem":
                errors.append("%s: bad memory %r" % (path, mem))
            elif width != mem_var.get("width"):
                errors.append("%s: mem_read width mismatch" % path)
            if var is not None and var.get("kind") not in ("wire", "output"):
                errors.append("%s: mem_read var not wire/output" % path)
            if var is not None and width != var.get("width"):
                errors.append("%s: mem_read driver width mismatch" % path)
            if node.get("expr") is None:
                errors.append("%s: mem_read address is null" % path)
            else:
                _validate_tree(node["expr"], path + ".expr", node_kinds,
                               node_widths, index, errors)

    seen_state = {}
    seen_driver = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        kind = node.get("kind")
        if kind in STATE_KINDS:
            key = (kind, node.get("var"))
            if key in seen_state:
                errors.append("nodes[%d]: duplicate %s node for var %r"
                              % (index, kind, node.get("var")))
            seen_state[key] = index
        elif kind in ("comb", "mem_read") and node.get("var") is not None:
            var_id = node.get("var")
            if var_id in seen_driver:
                errors.append("nodes[%d]: duplicate driver for var %r"
                              % (index, var_id))
            seen_driver[var_id] = index
    for var_id, var in var_by_id.items():
        kind = var.get("kind")
        if kind == "input" and ("input", var_id) not in seen_state:
            errors.append("var %d: missing input node" % var_id)
        if kind == "reg" and ("reg", var_id) not in seen_state:
            errors.append("var %d: missing reg node" % var_id)

    for index, sink in enumerate(sinks):
        if not isinstance(sink, dict):
            errors.append("sinks[%d]: not an object" % index)
            continue
        if sink.get("id") != index:
            errors.append("sinks[%d]: id is %r" % (index, sink.get("id")))
        _sink_errors(sink, "sinks[%d]" % index, var_by_id, node_kinds,
                     node_widths, errors)

    outputs = eir.get("outputs")
    if not isinstance(outputs, list):
        errors.append("outputs: not a list")
    else:
        if outputs != sorted(outputs):
            errors.append("outputs: not sorted")
        if len(set(outputs)) != len(outputs):
            errors.append("outputs: duplicates")
        for value in outputs:
            if not _is_int(value) or value not in var_by_id:
                errors.append("outputs: bad var %r" % value)
        if set(outputs) != top_vars:
            errors.append("outputs: does not match top vars")

    for var_id in top_vars:
        var = var_by_id[var_id]
        if var.get("kind") in ("wire", "output") and var_id not in seen_driver:
            errors.append("output var %d has no comb/mem_read driver" % var_id)

    stats = eir.get("stats")
    if isinstance(stats, dict):
        total = len(nodes) + len(sinks)
        if "M" in stats and stats["M"] != total:
            errors.append("stats.M mismatch")
        if "M_comb" in stats:
            count = sum(1 for k in node_kinds if k in ("comb", "mem_read"))
            if stats["M_comb"] != count:
                errors.append("stats.M_comb mismatch")
        if "M_state" in stats:
            count = sum(1 for k in node_kinds if k in STATE_KINDS)
            if stats["M_state"] != count:
                errors.append("stats.M_state mismatch")
        if "R" in stats:
            count = sum(1 for k in node_kinds if k == "reg")
            if stats["R"] != count:
                errors.append("stats.R mismatch")
        if "M_sink" in stats and stats["M_sink"] != len(sinks):
            errors.append("stats.M_sink mismatch")
    return errors


def validate_or_raise(eir):
    """Raise ``ValueError`` with all structural errors when invalid."""
    errors = validate(eir)
    if errors:
        raise ValueError("invalid EIR: " + "; ".join(errors[:20]))
    return eir
