"""Expression-tree optimization passes for EIR (Stage 2, E3).

The passes re-express N1/N2 ideas on the EIR contract: constant folding,
algebraic identities, slice/zext/sext/mux canonicalization, node and tree CSE,
dead-node elimination, single-use inlining and measured subtree extraction.
A node's expression tree stays indivisible for grouping; re-cutting only
changes which pure ops are materialized.

Every transformation preserves the v1 semantics of flatten(EIR).  The test
suite flattens before and after and compares gen.interp traces.
"""

import argparse
import collections
import copy
import json

NODE_COST = 3
COMMUTATIVE = frozenset(("and", "or", "xor", "add", "mul", "eq", "ne"))
VALUE_KINDS = frozenset(("comb", "mem_read"))
STATE_KINDS = frozenset(("input", "reg"))


def load(path):
    with open(path, "r") as f:
        return json.load(f)


def save(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")


def _mask(value, width):
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def _sext(value, width):
    if width <= 0:
        return 0
    if value & (1 << (width - 1)):
        return value - (1 << width)
    return value


def _sdiv(a, b, width):
    if b == 0:
        return 0
    sa = _sext(a, width)
    sb = _sext(b, width)
    q = abs(sa) // abs(sb)
    if (sa < 0) != (sb < 0):
        q = -q
    return _mask(q, width)


def _smod(a, b, width):
    if b == 0:
        return 0
    sa = _sext(a, width)
    sb = _sext(b, width)
    r = abs(sa) % abs(sb)
    if sa < 0:
        r = -r
    return _mask(r, width)


def _sar(a, b, width):
    if b >= width:
        return 0 if (a & (1 << (width - 1))) == 0 else ((1 << width) - 1)
    return _mask(_sext(a, width) >> b, width)


def _eval_op(name, signed, width, vals, arg_widths, lsb=None, count=None):
    m = _mask
    if name == "not":
        return m(~vals[0], width)
    if name == "neg":
        return m(-vals[0], width)
    if name == "and":
        return vals[0] & vals[1]
    if name == "or":
        return vals[0] | vals[1]
    if name == "xor":
        return vals[0] ^ vals[1]
    if name == "add":
        return m(vals[0] + vals[1], width)
    if name == "sub":
        return m(vals[0] - vals[1], width)
    if name == "mul":
        return m(vals[0] * vals[1], width)
    if name == "div":
        if signed:
            return _sdiv(vals[0], vals[1], width)
        return 0 if vals[1] == 0 else m(vals[0] // vals[1], width)
    if name == "mod":
        if signed:
            return _smod(vals[0], vals[1], width)
        return 0 if vals[1] == 0 else m(vals[0] % vals[1], width)
    if name == "shl":
        return 0 if vals[1] >= arg_widths[0] else m(vals[0] << vals[1], width)
    if name == "shr":
        return 0 if vals[1] >= arg_widths[0] else m(vals[0] >> vals[1], width)
    if name == "sar":
        return m(_sar(vals[0], vals[1], arg_widths[0]), width)
    if name in ("eq", "ne", "lt", "le", "gt", "ge"):
        if name in ("eq", "ne"):
            x, y = vals[0], vals[1]
        elif signed:
            x = _sext(vals[0], arg_widths[0])
            y = _sext(vals[1], arg_widths[1])
        else:
            x, y = vals[0], vals[1]
        if name == "eq":
            return 1 if x == y else 0
        if name == "ne":
            return 1 if x != y else 0
        if name == "lt":
            return 1 if x < y else 0
        if name == "le":
            return 1 if x <= y else 0
        if name == "gt":
            return 1 if x > y else 0
        return 1 if x >= y else 0
    if name == "logand":
        return 1 if (vals[0] != 0 and vals[1] != 0) else 0
    if name == "logor":
        return 1 if (vals[0] != 0 or vals[1] != 0) else 0
    if name == "lognot":
        return 1 if vals[0] == 0 else 0
    if name == "redand":
        return 1 if vals[0] == ((1 << arg_widths[0]) - 1) else 0
    if name == "redor":
        return 1 if vals[0] != 0 else 0
    if name == "redxor":
        return bin(vals[0]).count("1") & 1
    if name == "mux":
        return vals[1] if vals[0] != 0 else vals[2]
    if name == "concat":
        res = 0
        for i, value in enumerate(vals):
            res = (res << arg_widths[i]) | value
        return m(res, width)
    if name == "slice":
        return m(vals[0] >> lsb, width)
    if name == "sext":
        return m(_sext(vals[0], arg_widths[0]), width)
    if name == "zext":
        return m(vals[0], width)
    if name == "replicate":
        res = 0
        for _ in range(count):
            res = (res << arg_widths[0]) | vals[0]
        return m(res, width)
    raise ValueError("unknown op %r" % name)


def _key(tree):
    if "node" in tree:
        return ("n", tree["node"])
    if "const" in tree:
        return ("c", _mask(int(tree["const"]), tree["width"]),
                tree["width"], bool(tree.get("signed", False)))
    args = tree.get("args", ())
    keys = tuple(_key(a) for a in args)
    if tree["op"] in COMMUTATIVE and len(keys) == 2 and keys[0] > keys[1]:
        keys = (keys[1], keys[0])
    return ("o", tree["op"], tree["width"],
            bool(tree.get("signed", False)), tree.get("lsb"),
            tree.get("count"), keys)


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


def _node_width_map(eir):
    return {n["id"]: n["width"] for n in eir.get("nodes", [])}


def _node_signed_map(eir):
    return {n["id"]: bool(n.get("signed", False))
            for n in eir.get("nodes", [])}


def _width(tree, widths):
    if "width" in tree:
        return tree["width"]
    return widths.get(tree.get("node"), 0)


def _signed(tree, signs):
    if "signed" in tree:
        return bool(tree["signed"])
    return signs.get(tree.get("node"), False)


def _const_value(tree):
    if "const" in tree:
        return _mask(int(tree["const"]), tree["width"])
    return None


class _Ctx(object):
    __slots__ = ("widths", "signs", "stats")

    def __init__(self, eir, stats):
        self.widths = _node_width_map(eir)
        self.signs = _node_signed_map(eir)
        self.stats = stats

    def width(self, tree):
        return _width(tree, self.widths)

    def signed(self, tree):
        return _signed(tree, self.signs)

    def match(self, tree, width, signed):
        return self.width(tree) == width and self.signed(tree) == signed


def _mk(op, width, signed, args, **extra):
    tree = {"op": op, "width": width, "signed": bool(signed), "args": args}
    for key in ("lsb", "count"):
        if key in extra and extra[key] is not None:
            tree[key] = extra[key]
    return tree


def _mk_const(value, width, signed):
    return {"const": str(_mask(value, width)), "width": width,
            "signed": bool(signed)}


def _simplify(tree, ctx):
    if not isinstance(tree, dict) or "op" not in tree:
        return tree
    stats = ctx.stats
    args = [_simplify(a, ctx) for a in tree.get("args", ())]
    node = {"op": tree["op"], "width": tree["width"],
            "signed": bool(tree.get("signed", False)), "args": args}
    if "lsb" in tree:
        node["lsb"] = tree["lsb"]
    if "count" in tree:
        node["count"] = tree["count"]

    if args and all("const" in a for a in args):
        vals = [_mask(int(a["const"]), a["width"]) for a in args]
        widths = [a["width"] for a in args]
        try:
            value = _eval_op(node["op"], node["signed"], node["width"],
                             vals, widths, node.get("lsb"), node.get("count"))
        except (ValueError, IndexError):
            value = None
        if value is not None:
            stats["fold"] += 1
            return _mk_const(value, node["width"], node["signed"])

    for _ in range(16):
        new = _rule(node, ctx)
        if new is None:
            break
        node = new
        if "op" not in node:
            break
    return node


def _rule(node, ctx):
    stats = ctx.stats
    name = node["op"]
    width = node["width"]
    signed = node["signed"]
    args = node.get("args", [])

    if name in COMMUTATIVE and len(args) == 2:
        if repr(_key(args[0])) > repr(_key(args[1])):
            stats["canon"] += 1
            node["args"] = [args[1], args[0]]
            return node

    def elide(src, tag):
        if ctx.match(src, width, signed):
            stats[tag] += 1
            return src
        return None

    def const(value, tag):
        stats[tag] += 1
        return _mk_const(value, width, signed)

    if name == "mux":
        cond, then, other = args
        if _key(then) == _key(other):
            result = elide(then, "mux_same")
            if result is not None:
                return result
        cv = _const_value(cond)
        if cv is not None:
            branch = then if cv != 0 else other
            result = elide(branch, "mux_const")
            if result is not None:
                return result
            bv = _const_value(branch)
            if bv is not None:
                return const(bv, "mux_const_val")
        if width == 1 and ctx.width(cond) == 1:
            tv = _const_value(then)
            ev = _const_value(other)
            if tv == 1 and ev == 0:
                result = elide(cond, "mux_to_cond")
                if result is not None:
                    return result
            if tv == 0 and ev == 1 and ctx.signed(cond) is False:
                stats["mux_to_not"] += 1
                return _mk("not", 1, False, [cond])
        if then.get("op") == "mux" and _key(then["args"][0]) == _key(cond):
            if (then["width"] == width and then["signed"] == signed):
                stats["mux_nest"] += 1
                return _mk("mux", width, signed,
                           [cond, then["args"][1], other])
        if other.get("op") == "mux" and _key(other["args"][0]) == _key(cond):
            if (other["width"] == width and other["signed"] == signed):
                stats["mux_nest"] += 1
                return _mk("mux", width, signed,
                           [cond, then, other["args"][2]])
        return None

    if name == "not":
        x = args[0]
        if x.get("op") == "not":
            inner = x["args"][0]
            if ctx.width(inner) == width and x["width"] == width:
                result = elide(inner, "not_not")
                if result is not None:
                    return result
        return None

    if name == "neg":
        x = args[0]
        if x.get("op") == "neg":
            inner = x["args"][0]
            if ctx.width(inner) == width and x["width"] == width:
                result = elide(inner, "neg_neg")
                if result is not None:
                    return result
        return None

    if name == "slice":
        x = args[0]
        lsb = node.get("lsb", 0)
        xw = ctx.width(x)
        if x.get("op") == "slice":
            inner = x["args"][0]
            if lsb + width <= x["width"]:
                stats["slice_slice"] += 1
                return _mk("slice", width, signed, [inner],
                           lsb=x.get("lsb", 0) + lsb)
        if lsb >= xw:
            return const(0, "slice_oob")
        if x.get("op") in ("zext", "sext"):
            src = x["args"][0]
            if lsb + width <= ctx.width(src):
                stats["slice_" + x["op"]] += 1
                return _mk("slice", width, signed, [src], lsb=lsb)
        if x.get("op") == "concat":
            widths = [ctx.width(a) for a in x["args"]]
            total = sum(widths)
            pos = total
            ranges = []
            for aid, aw in zip(x["args"], widths):
                pos -= aw
                ranges.append((pos, pos + aw, aid))
            for start, end, aid in ranges:
                if start <= lsb and lsb + width <= end:
                    stats["slice_concat"] += 1
                    return _mk("slice", width, signed, [aid],
                               lsb=lsb - start)
            selected = [aid for start, end, aid in ranges
                        if start >= lsb and end <= lsb + width]
            if selected and sum(ctx.width(a) for a in selected) == width:
                stats["slice_concat"] += 1
                if len(selected) == 1:
                    return _mk("slice", width, signed, selected, lsb=0)
                return _mk("concat", width, signed, selected)
        if x.get("op") in ("shl", "shr"):
            shift = _const_value(x["args"][1])
            if shift is not None:
                src = x["args"][0]
                sw = ctx.width(src)
                if shift >= sw:
                    return const(0, "slice_shift_oob")
                if x["op"] == "shl":
                    if lsb >= shift and lsb - shift + width <= sw:
                        stats["slice_shl"] += 1
                        return _mk("slice", width, signed, [src],
                                   lsb=lsb - shift)
                else:
                    if lsb + shift + width <= sw:
                        stats["slice_shr"] += 1
                        return _mk("slice", width, signed, [src],
                                   lsb=lsb + shift)
        if lsb == 0 and width == xw:
            result = elide(x, "slice_full")
            if result is not None:
                return result
        return None

    if name == "zext":
        x = args[0]
        if ctx.match(x, width, signed):
            return elide(x, "zext_same")
        if x.get("op") == "zext":
            stats["zext_zext"] += 1
            return _mk("zext", width, signed, [x["args"][0]])
        return None

    if name == "sext":
        x = args[0]
        if ctx.match(x, width, signed):
            return elide(x, "sext_same")
        if x.get("op") == "sext":
            stats["sext_sext"] += 1
            return _mk("sext", width, signed, [x["args"][0]])
        if x.get("op") == "zext" and ctx.width(x["args"][0]) == x["width"]:
            stats["sext_zext"] += 1
            return _mk("sext", width, signed, [x["args"][0]])
        return None

    if name in ("and", "or", "xor"):
        a, b = args
        av = _const_value(a)
        bv = _const_value(b)
        full = _mask(-1, width)
        if name == "and":
            if av == 0 or bv == 0:
                return const(0, "and_zero")
            for value, other in ((av, b), (bv, a)):
                if value is not None and (value & full) == full:
                    result = elide(other, "and_full")
                    if result is not None:
                        return result
            if _key(a) == _key(b):
                result = elide(a, "and_same")
                if result is not None:
                    return result
        elif name == "or":
            for value, other in ((av, b), (bv, a)):
                if value == 0:
                    result = elide(other, "or_zero")
                    if result is not None:
                        return result
                if value is not None and (value & full) == full:
                    return const(full, "or_full")
            if _key(a) == _key(b):
                result = elide(a, "or_same")
                if result is not None:
                    return result
        else:
            for value, other in ((av, b), (bv, a)):
                if value == 0:
                    result = elide(other, "xor_zero")
                    if result is not None:
                        return result
            if _key(a) == _key(b):
                return const(0, "xor_same")
        return None

    if name == "add":
        a, b = args
        for value, other in ((_const_value(a), b), (_const_value(b), a)):
            if value == 0:
                result = elide(other, "add_zero")
                if result is not None:
                    return result
        return None

    if name == "sub":
        a, b = args
        if _const_value(b) == 0:
            result = elide(a, "sub_zero")
            if result is not None:
                return result
        if _key(a) == _key(b):
            return const(0, "sub_same")
        return None

    if name == "mul":
        a, b = args
        av = _const_value(a)
        bv = _const_value(b)
        if av == 0 or bv == 0:
            return const(0, "mul_zero")
        for value, other in ((av, b), (bv, a)):
            if value == 1:
                result = elide(other, "mul_one")
                if result is not None:
                    return result
        return None

    if name == "div":
        if _const_value(args[1]) == 1:
            result = elide(args[0], "div_one")
            if result is not None:
                return result
        return None

    if name == "mod":
        if _const_value(args[1]) == 1:
            return const(0, "mod_one")
        return None

    if name in ("shl", "shr", "sar"):
        a, b = args
        shift = _const_value(b)
        if shift == 0:
            result = elide(a, "shift_zero")
            if result is not None:
                return result
        if shift is not None and name in ("shl", "shr"):
            if shift >= ctx.width(a):
                return const(0, "shift_oob")
        return None

    if name in ("eq", "ne", "lt", "le", "gt", "ge"):
        if _key(args[0]) == _key(args[1]):
            value = 1 if name in ("eq", "le", "ge") else 0
            return const(value, "cmp_same")
        return None

    if name == "logand":
        a, b = args
        av = _const_value(a)
        bv = _const_value(b)
        if av == 0 or bv == 0:
            return const(0, "logand_zero")
        if av is not None and bv is not None:
            return const(1 if av and bv else 0, "logand_const")
        return None

    if name == "logor":
        a, b = args
        av = _const_value(a)
        bv = _const_value(b)
        if av is not None and av != 0:
            return const(1, "logor_one")
        if bv is not None and bv != 0:
            return const(1, "logor_one")
        if av == 0:
            result = elide(b, "logor_zero")
            if result is not None:
                return result
        if bv == 0:
            result = elide(a, "logor_zero")
            if result is not None:
                return result
        return None

    if name == "concat" and len(args) == 1:
        result = elide(args[0], "concat_one")
        if result is not None:
            return result
        return None

    if name == "replicate" and node.get("count") == 1:
        result = elide(args[0], "replicate_one")
        if result is not None:
            return result
        return None

    return None


def _simplify_all(eir, stats):
    ctx = _Ctx(eir, stats)
    for node in eir.get("nodes", []):
        if node.get("expr") is not None:
            node["expr"] = _simplify(node["expr"], ctx)
    for sink in eir.get("sinks", []):
        if sink.get("kind") == "mem_write":
            for key in ("addr", "data", "enable"):
                if sink.get(key) is not None:
                    sink[key] = _simplify(sink[key], ctx)
        elif sink.get("kind") in ("fwrite", "display"):
            sink["args"] = [_simplify(a, ctx) for a in sink.get("args", ())]
            if sink.get("enable") is not None:
                sink["enable"] = _simplify(sink["enable"], ctx)


def _required_vars(eir):
    required = set(eir.get("outputs", ()))
    for var in eir.get("vars", ()):
        if var.get("top"):
            required.add(var["id"])
    return required


def _map_leaves(tree, redirect):
    if not isinstance(tree, dict):
        return
    if "node" in tree:
        nid = tree["node"]
        if nid in redirect:
            tree["node"] = redirect[nid]
        return
    for arg in tree.get("args", ()):
        _map_leaves(arg, redirect)


def _apply_redirects(eir, redirect):
    if not redirect:
        return
    for node in eir.get("nodes", []):
        if node.get("expr") is not None:
            _map_leaves(node["expr"], redirect)
    for sink in eir.get("sinks", []):
        if sink.get("kind") == "mem_write":
            for key in ("addr", "data", "enable"):
                if sink.get(key) is not None:
                    _map_leaves(sink[key], redirect)
        elif sink.get("kind") in ("fwrite", "display"):
            for arg in sink.get("args", ()):
                _map_leaves(arg, redirect)
            if sink.get("enable") is not None:
                _map_leaves(sink["enable"], redirect)


def _node_signature(node):
    kind = node.get("kind")
    if kind == "comb":
        return ("comb", node["width"], bool(node.get("signed", False)),
                _key(node["expr"]))
    if kind == "mem_read":
        return ("mem_read", node.get("mem"), node["width"],
                bool(node.get("signed", False)), _key(node["expr"]))
    return None


def _cse_nodes(eir, stats):
    required = _required_vars(eir)
    groups = {}
    for node in eir.get("nodes", []):
        sig = _node_signature(node)
        if sig is not None:
            groups.setdefault(sig, []).append(node)
    redirect = {}
    remove = set()
    for sig in sorted(groups, key=lambda s: (str(s),)):
        members = groups[sig]
        if len(members) < 2:
            continue
        rep = None
        for node in members:
            if node.get("var") is not None and node["var"] in required:
                rep = node
                break
        if rep is None:
            rep = members[0]
        for node in members:
            if node is rep:
                continue
            if node.get("var") is not None and node["var"] in required:
                if node["var"] == rep.get("var"):
                    remove.add(node["id"])
                    redirect[node["id"]] = rep["id"]
                continue
            if rep.get("var") is None and node.get("var") is not None:
                rep["var"] = node["var"]
            remove.add(node["id"])
            redirect[node["id"]] = rep["id"]
            stats["cse_node"] += 1
    if not redirect:
        return
    _apply_redirects(eir, redirect)
    eir["nodes"] = [n for n in eir.get("nodes", ())
                    if n["id"] not in remove]


def _roots(eir):
    roots = []
    for node in eir.get("nodes", []):
        if node.get("kind") in VALUE_KINDS or node.get("kind") == "reg":
            roots.append((node, "expr", node["expr"]))
    for sink in eir.get("sinks", []):
        kind = sink.get("kind")
        if kind == "mem_write":
            for key in ("addr", "data", "enable"):
                if sink.get(key) is not None:
                    roots.append((sink, key, sink[key]))
        elif kind in ("fwrite", "display"):
            for idx, arg in enumerate(sink.get("args", ())):
                roots.append((sink, ("args", idx), arg))
            if sink.get("enable") is not None:
                roots.append((sink, "enable", sink["enable"]))
    return roots


def _get_root(container, slot):
    if isinstance(slot, tuple):
        return container[slot[0]][slot[1]]
    return container[slot]


def _set_root(container, slot, tree):
    if isinstance(slot, tuple):
        container[slot[0]][slot[1]] = tree
    else:
        container[slot] = tree


def _replace_at(tree, path, new):
    if not path:
        return new
    key = path[0]
    tree["args"][key] = _replace_at(tree["args"][key], path[1:], new)
    return tree


def _collect(tree, container, slot, path, is_node_root, out):
    if not isinstance(tree, dict) or "op" not in tree:
        return
    if not (is_node_root and not path):
        sig = _key(tree)
        out.setdefault(sig, []).append(
            (container, slot, tuple(path), tree_ops(tree), tree))
    for idx, arg in enumerate(tree.get("args", ())):
        _collect(arg, container, slot, path + [idx], False, out)


def _new_comb(eir, tree):
    node = {"id": len(eir["nodes"]), "kind": "comb",
            "width": tree["width"], "signed": bool(tree.get("signed", False)),
            "var": None, "mem": None, "expr": tree}
    eir["nodes"].append(node)
    return node["id"]


def _extract_repeats(eir, stats):
    occurrences = {}
    for container, slot, tree in _roots(eir):
        _collect(tree, container, slot, [], True, occurrences)
    candidates = []
    for sig, occ in occurrences.items():
        if len(occ) < 2:
            continue
        ops = occ[0][3]
        if ops < 2 or (len(occ) - 1) * ops <= NODE_COST:
            continue
        if ops < 4 and len(occ) < 4:
            continue
        candidates.append((ops, len(occ), sig, occ))
    candidates.sort(key=lambda x: (-x[0], -x[1], str(x[2])))
    claimed = []
    for ops, count, sig, occ in candidates[:256]:
        usable = []
        for item in occ:
            container, slot, path, _, tree = item
            conflict = False
            for c_container, c_slot, c_path in claimed:
                if c_container is not container or c_slot != slot:
                    continue
                if c_path[:len(path)] == path or path[:len(c_path)] == c_path:
                    conflict = True
                    break
            if not conflict:
                usable.append(item)
        if len(usable) < 2:
            continue
        sample = usable[0][4]
        node_id = _new_comb(eir, copy.deepcopy(sample))
        stats["extract_repeat"] += 1
        for container, slot, path, _, tree in usable:
            root = _get_root(container, slot)
            replaced = _replace_at(root, list(path), {"node": node_id})
            _set_root(container, slot, replaced)
            claimed.append((container, slot, path))


def _ref_counts(eir):
    counts = collections.Counter()
    for node in eir.get("nodes", []):
        if node.get("expr") is not None:
            for leaf in tree_leaves(node["expr"]):
                counts[leaf] += 1
    for sink in eir.get("sinks", []):
        for tree in _sink_trees(sink):
            if tree is not None:
                for leaf in tree_leaves(tree):
                    counts[leaf] += 1
    return counts


def _leaf_refs(eir):
    refs = collections.defaultdict(list)

    def walk(tree, container, slot, path):
        if not isinstance(tree, dict):
            return
        if "node" in tree:
            refs[tree["node"]].append((container, slot, tuple(path)))
            return
        for idx, arg in enumerate(tree.get("args", ())):
            walk(arg, container, slot, path + [idx])

    for container, slot, tree in _roots(eir):
        walk(tree, container, slot, [])
    return refs


def _inline_single_use(eir, max_expr_ops, stats, inline_multi=False):
    required = _required_vars(eir)
    for _ in range(8):
        refs = _leaf_refs(eir)
        changed = 0
        for node in sorted(eir.get("nodes", []), key=lambda n: n["id"]):
            if node.get("kind") != "comb":
                continue
            if node.get("var") is not None and node["var"] in required:
                continue
            occ = refs.get(node["id"], ())
            uses = len(occ)
            if uses == 0:
                continue
            ops = tree_ops(node["expr"])
            if uses > 1 and (not inline_multi
                             or (uses - 1) * ops > NODE_COST):
                continue
            per_root = {}
            for container, slot, path in occ:
                per_root.setdefault((id(container), slot),
                                    [container, slot, []])[2].append(path)
            fits = True
            for key, (container, slot, paths) in per_root.items():
                root = _get_root(container, slot)
                if tree_ops(root) + len(paths) * ops > max_expr_ops:
                    fits = False
                    break
            if not fits:
                continue
            for container, slot, path in occ:
                root = _get_root(container, slot)
                root = _replace_at(root, list(path),
                                   copy.deepcopy(node["expr"]))
                _set_root(container, slot, root)
            stats["inline"] += uses
            changed += 1
        if not changed:
            break


def _bound_tree(tree, eir, max_expr_ops, stats):
    if not isinstance(tree, dict) or "op" not in tree:
        return tree
    tree["args"] = [_bound_tree(a, eir, max_expr_ops, stats)
                    for a in tree.get("args", ())]
    while tree_ops(tree) > max_expr_ops:
        best = None
        best_ops = -1
        for idx, arg in enumerate(tree.get("args", ())):
            if isinstance(arg, dict) and "op" in arg:
                ops = tree_ops(arg)
                if ops > best_ops:
                    best_ops = ops
                    best = idx
        if best is None:
            break
        node_id = _new_comb(eir, copy.deepcopy(tree["args"][best]))
        tree["args"][best] = {"node": node_id}
        stats["extract_bound"] += 1
    return tree


def _bound_all(eir, max_expr_ops, stats):
    for node in eir.get("nodes", []):
        if node.get("expr") is not None:
            node["expr"] = _bound_tree(node["expr"], eir, max_expr_ops, stats)
    for sink in eir.get("sinks", []):
        if sink.get("kind") == "mem_write":
            for key in ("addr", "data", "enable"):
                if sink.get(key) is not None:
                    sink[key] = _bound_tree(sink[key], eir, max_expr_ops,
                                            stats)
        elif sink.get("kind") in ("fwrite", "display"):
            sink["args"] = [_bound_tree(a, eir, max_expr_ops, stats)
                            for a in sink.get("args", ())]
            if sink.get("enable") is not None:
                sink["enable"] = _bound_tree(sink["enable"], eir,
                                             max_expr_ops, stats)


def _dce(eir, stats):
    required = _required_vars(eir)
    removed = 0
    while True:
        counts = _ref_counts(eir)
        dead = set()
        for node in eir.get("nodes", []):
            if node.get("kind") not in VALUE_KINDS:
                continue
            if counts.get(node["id"], 0):
                continue
            if node.get("var") is not None and node["var"] in required:
                continue
            dead.add(node["id"])
        if not dead:
            break
        eir["nodes"] = [n for n in eir.get("nodes", ())
                        if n["id"] not in dead]
        removed += len(dead)
    stats["dce"] += removed


def _renumber(eir):
    nodes = eir.get("nodes", [])
    by_id = {n["id"]: n for n in nodes}
    ids = sorted(by_id)
    succ = {nid: [] for nid in ids}
    indeg = {nid: 0 for nid in ids}
    for nid in ids:
        node = by_id[nid]
        deps = set()
        if node.get("expr") is not None:
            for leaf in tree_leaves(node["expr"]):
                other = by_id.get(leaf)
                if other is None:
                    raise ValueError("missing node %d" % leaf)
                if other.get("kind") in VALUE_KINDS and leaf != nid:
                    deps.add(leaf)
        for dep in deps:
            succ[dep].append(nid)
            indeg[nid] += 1
    import heapq
    heap = [(nid, nid) for nid in ids if indeg[nid] == 0]
    heapq.heapify(heap)
    order = []
    while heap:
        _, nid = heapq.heappop(heap)
        order.append(nid)
        for s in sorted(succ[nid]):
            indeg[s] -= 1
            if indeg[s] == 0:
                heapq.heappush(heap, (s, s))
    if len(order) != len(ids):
        raise ValueError("value dependency cycle in EIR")
    remap = {old: new for new, old in enumerate(order)}
    for node in nodes:
        if node.get("expr") is not None:
            _map_leaves(node["expr"], remap)
    for sink in eir.get("sinks", []):
        if sink.get("kind") == "mem_write":
            for key in ("addr", "data", "enable"):
                if sink.get(key) is not None:
                    _map_leaves(sink[key], remap)
        elif sink.get("kind") in ("fwrite", "display"):
            for arg in sink.get("args", ()):
                _map_leaves(arg, remap)
            if sink.get("enable") is not None:
                _map_leaves(sink["enable"], remap)
    new_nodes = []
    for new, old in enumerate(order):
        node = by_id[old]
        node["id"] = new
        new_nodes.append(node)
    eir["nodes"] = new_nodes


def optimize(eir, max_expr_ops=64, inline=True, extract=True,
             inline_multi=False, rounds=3):
    stats = collections.Counter()
    for _ in range(rounds):
        before = (len(eir.get("nodes", ())),
                  sum(tree_ops(n.get("expr")) for n in eir.get("nodes", ())))
        _simplify_all(eir, stats)
        _cse_nodes(eir, stats)
        if extract:
            _extract_repeats(eir, stats)
        if inline:
            _inline_single_use(eir, max_expr_ops, stats, inline_multi)
        _bound_all(eir, max_expr_ops, stats)
        _dce(eir, stats)
        _renumber(eir)
        after = (len(eir.get("nodes", ())),
                 sum(tree_ops(n.get("expr")) for n in eir.get("nodes", ())))
        if after == before:
            break
    _simplify_all(eir, stats)
    _cse_nodes(eir, stats)
    _dce(eir, stats)
    _renumber(eir)
    st = eir.setdefault("stats", {})
    st["opt"] = dict(stats)
    st["opt"]["tree_ops"] = sum(tree_ops(n.get("expr"))
                                for n in eir.get("nodes", ()))
    return eir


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
            depths.append(tree_depth(node.get("expr")))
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
    kinds = collections.Counter(n.get("kind") for n in nodes)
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


def _group_cut(eir, cap=35):
    from . import group as group_mod
    result = group_mod.partition(eir, cap=cap)
    return result["stats"]["cut_edges"], result["stats"]["groups"]


def report(before, after, cap=35, with_c=True):
    b = census(before)
    a = census(after)
    out = {"before": b, "after": a}
    if with_c:
        cb, gb = _group_cut(before, cap)
        ca, ga = _group_cut(after, cap)
        out["before_group"] = {"cut_edges": cb, "groups": gb, "cap": cap}
        out["after_group"] = {"cut_edges": ca, "groups": ga, "cap": cap}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--eir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-expr-ops", type=int, default=64)
    ap.add_argument("--no-inline", action="store_true")
    ap.add_argument("--no-extract", action="store_true")
    ap.add_argument("--inline-multi", action="store_true")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--report", default=None)
    ap.add_argument("--group-cap", type=int, default=35)
    ap.add_argument("--no-c", action="store_true")
    args = ap.parse_args(argv)

    before = load(args.eir)
    after = optimize(copy.deepcopy(before),
                     max_expr_ops=args.max_expr_ops,
                     inline=not args.no_inline,
                     extract=not args.no_extract,
                     inline_multi=args.inline_multi,
                     rounds=args.rounds)
    save(args.out, after)
    info = report(before, after, cap=args.group_cap,
                  with_c=not args.no_c)
    print(json.dumps(info, sort_keys=True, indent=2))
    if args.report:
        save(args.report, info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
