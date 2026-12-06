"""Constant folding and algebraic simplification for the Stage 1 IR."""

import collections

from . import rewrite
from . import util
from .pipeline import register

_COMMUTATIVE = frozenset(("and", "or", "xor", "add", "mul", "eq", "ne"))


def _sext(v, w):
    if w <= 0:
        return 0
    if v & (1 << (w - 1)):
        return v - (1 << w)
    return v


def _sdiv(a, b, w):
    if b == 0:
        return 0
    sa = _sext(a, w)
    sb = _sext(b, w)
    q = abs(sa) // abs(sb)
    if (sa < 0) != (sb < 0):
        q = -q
    return util.mask(q, w)


def _smod(a, b, w):
    if b == 0:
        return 0
    sa = _sext(a, w)
    sb = _sext(b, w)
    r = abs(sa) % abs(sb)
    if sa < 0:
        r = -r
    return util.mask(r, w)


def _sar(a, b, w):
    if b >= w:
        return 0 if (a & (1 << (w - 1))) == 0 else ((1 << w) - 1)
    return util.mask(_sext(a, w) >> b, w)


def eval_pure(name, signed, width, vals, arg_widths, lsb=None, count=None):
    """Evaluate a pure op on constant argument values, mirroring interp.py."""
    m = util.mask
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
            x, y = _sext(vals[0], arg_widths[0]), _sext(vals[1], arg_widths[1])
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
        for i, v in enumerate(vals):
            res = (res << arg_widths[i]) | v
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


def _can_replace(o, tops, keep_ops):
    return o["id"] not in keep_ops and (
        o.get("dst") is None or o["dst"] not in tops)


def _const(o, value, tops, keep_ops, const_val, stats):
    if not _can_replace(o, tops, keep_ops):
        return False
    rewrite.set_const(o, value, o["width"])
    const_val[o["id"]] = util.mask(value, o["width"])
    stats["const"] += 1
    return True


def _elide(d, o, src, tops, keep_ops, redirect, stats):
    if rewrite.elide(d, o, src["id"], tops, keep_ops, redirect):
        stats["elide"] += 1
        return True
    stats["copy"] += 1
    return False


def _slice_concat(o, x, by_id, rid, d, tops, keep_ops, redirect, stats):
    widths = [by_id[rid(a)]["width"] for a in x["args"]]
    total = sum(widths)
    lsb = o.get("lsb", 0)
    if lsb == 0 and o["width"] == total:
        return _elide(d, o, x, tops, keep_ops, redirect, stats)
    pos = total
    ranges = []
    for aid, w in zip(x["args"], widths):
        pos -= w
        ranges.append((pos, pos + w, aid))
    for s, e, aid in ranges:
        if s <= lsb and lsb + o["width"] <= e:
            o["args"] = [aid]
            o["lsb"] = lsb - s
            stats["slice_concat"] += 1
            return True
    lo, hi = lsb, lsb + o["width"]
    sel = [aid for s, e, aid in ranges if s >= lo and e <= hi]
    if sel and sum(by_id[rid(a)]["width"] for a in sel) == o["width"]:
        if len(sel) == 1:
            o["args"] = sel
            o["lsb"] = 0
        else:
            o["op"] = "concat"
            o["args"] = sel
            o.pop("lsb", None)
        stats["slice_concat"] += 1
        return True
    return False


def _rule(d, o, by_id, const_val, tops, keep_ops, redirect, stats):
    name = o["op"]
    rid = lambda x: rewrite.find(redirect, x)
    args = [by_id[rid(x)] for x in o.get("args", ())]
    if name in _COMMUTATIVE and len(args) == 2 and args[0]["id"] > args[1]["id"]:
        o["args"] = [args[1]["id"], args[0]["id"]]
        args = [args[1], args[0]]
        stats["canon"] += 1
        return True
    cv = lambda a: const_val.get(a["id"])

    if name == "mux":
        c, t, e = args
        if t["id"] == e["id"] and t["width"] == o["width"]:
            return _elide(d, o, t, tops, keep_ops, redirect, stats)
        ct = cv(c)
        if ct is not None:
            br = t if ct else e
            if br["width"] == o["width"]:
                return _elide(d, o, br, tops, keep_ops, redirect, stats)
            bv = cv(br)
            if bv is not None and bv == util.mask(bv, o["width"]):
                return _const(o, bv, tops, keep_ops, const_val, stats)
        if o["width"] == 1 and c["width"] == 1:
            tv, ev = cv(t), cv(e)
            if tv == 1 and ev == 0:
                return _elide(d, o, c, tops, keep_ops, redirect, stats)
            if tv == 0 and ev == 1:
                o["op"] = "not"
                o["args"] = [c["id"]]
                o["signed"] = False
                stats["mux_not"] += 1
                return True
        if t["op"] == "mux" and rid(t["args"][0]) == c["id"]:
            o["args"] = [c["id"], t["args"][1], e["id"]]
            stats["mux_nest"] += 1
            return True
        if e["op"] == "mux" and rid(e["args"][0]) == c["id"]:
            o["args"] = [c["id"], t["id"], e["args"][2]]
            stats["mux_nest"] += 1
            return True
        return False

    if name == "not":
        x = args[0]
        if x["op"] == "not":
            inner = by_id[rid(x["args"][0])]
            if x["width"] == o["width"] and inner["width"] == o["width"]:
                return _elide(d, o, inner, tops, keep_ops, redirect, stats)
        return False

    if name == "neg":
        x = args[0]
        if x["op"] == "neg":
            inner = by_id[rid(x["args"][0])]
            if x["width"] == o["width"] and inner["width"] == o["width"]:
                return _elide(d, o, inner, tops, keep_ops, redirect, stats)
        return False

    if name == "slice":
        x = args[0]
        lsb = o.get("lsb", 0)
        if x["op"] == "slice":
            if lsb + o["width"] <= x["width"]:
                src = by_id[rid(x["args"][0])]
                o["args"] = [src["id"]]
                o["lsb"] = x.get("lsb", 0) + lsb
                stats["slice_slice"] += 1
                return True
            if lsb >= x["width"]:
                return _const(o, 0, tops, keep_ops, const_val, stats)
        if x["op"] == "zext":
            src = by_id[rid(x["args"][0])]
            if lsb + o["width"] <= src["width"]:
                o["args"] = [src["id"]]
                stats["slice_zext"] += 1
                return True
            if lsb >= src["width"]:
                return _const(o, 0, tops, keep_ops, const_val, stats)
        if x["op"] == "sext":
            src = by_id[rid(x["args"][0])]
            if lsb + o["width"] <= src["width"]:
                o["args"] = [src["id"]]
                stats["slice_sext"] += 1
                return True
        if x["op"] == "concat":
            if _slice_concat(o, x, by_id, rid, d, tops, keep_ops, redirect, stats):
                return True
        if x["op"] == "shl":
            c = cv(by_id[rid(x["args"][1])])
            if c is not None:
                src = by_id[rid(x["args"][0])]
                if c >= src["width"]:
                    return _const(o, 0, tops, keep_ops, const_val, stats)
                if lsb >= c and lsb - c + o["width"] <= src["width"]:
                    o["args"] = [src["id"]]
                    o["lsb"] = lsb - c
                    stats["slice_shl"] += 1
                    return True
        if x["op"] == "shr":
            c = cv(by_id[rid(x["args"][1])])
            if c is not None:
                src = by_id[rid(x["args"][0])]
                if c >= src["width"]:
                    return _const(o, 0, tops, keep_ops, const_val, stats)
                if lsb + c + o["width"] <= src["width"]:
                    o["args"] = [src["id"]]
                    o["lsb"] = lsb + c
                    stats["slice_shr"] += 1
                    return True
        if lsb == 0 and o["width"] == x["width"]:
            return _elide(d, o, x, tops, keep_ops, redirect, stats)
        return False

    if name == "zext":
        x = args[0]
        if x["width"] == o["width"]:
            return _elide(d, o, x, tops, keep_ops, redirect, stats)
        if x["op"] == "zext":
            src = by_id[rid(x["args"][0])]
            o["args"] = [src["id"]]
            stats["zext_zext"] += 1
            return True
        return False

    if name == "sext":
        x = args[0]
        if x["width"] == o["width"]:
            return _elide(d, o, x, tops, keep_ops, redirect, stats)
        if x["op"] == "sext":
            src = by_id[rid(x["args"][0])]
            o["args"] = [src["id"]]
            stats["sext_sext"] += 1
            return True
        if x["op"] == "zext":
            src = by_id[rid(x["args"][0])]
            if src["width"] == x["width"]:
                o["args"] = [src["id"]]
                stats["sext_zext"] += 1
                return True
        return False

    if name in ("and", "or", "xor"):
        a, b = args
        av, bv = cv(a), cv(b)
        full = util.mask(-1, o["width"])
        if name == "and":
            if av == 0 or bv == 0:
                return _const(o, 0, tops, keep_ops, const_val, stats)
            for k, other in ((av, b), (bv, a)):
                if k is not None and (k & full) == full \
                        and other["width"] == o["width"]:
                    return _elide(d, o, other, tops, keep_ops, redirect, stats)
            if a["id"] == b["id"] and a["width"] == o["width"]:
                return _elide(d, o, a, tops, keep_ops, redirect, stats)
        elif name == "or":
            for k, other in ((av, b), (bv, a)):
                if k == 0 and other["width"] == o["width"]:
                    return _elide(d, o, other, tops, keep_ops, redirect, stats)
                if k == full and other["width"] <= o["width"]:
                    return _const(o, full, tops, keep_ops, const_val, stats)
            if a["id"] == b["id"] and a["width"] == o["width"]:
                return _elide(d, o, a, tops, keep_ops, redirect, stats)
        else:
            for k, other in ((av, b), (bv, a)):
                if k == 0 and other["width"] == o["width"]:
                    return _elide(d, o, other, tops, keep_ops, redirect, stats)
            if a["id"] == b["id"]:
                return _const(o, 0, tops, keep_ops, const_val, stats)
        return False

    if name == "add":
        a, b = args
        av, bv = cv(a), cv(b)
        if av == 0 and b["width"] == o["width"]:
            return _elide(d, o, b, tops, keep_ops, redirect, stats)
        if bv == 0 and a["width"] == o["width"]:
            return _elide(d, o, a, tops, keep_ops, redirect, stats)
        return False

    if name == "sub":
        a, b = args
        if cv(b) == 0 and a["width"] == o["width"]:
            return _elide(d, o, a, tops, keep_ops, redirect, stats)
        if a["id"] == b["id"]:
            return _const(o, 0, tops, keep_ops, const_val, stats)
        return False

    if name == "mul":
        a, b = args
        av, bv = cv(a), cv(b)
        if av == 0 or bv == 0:
            return _const(o, 0, tops, keep_ops, const_val, stats)
        if av == 1 and b["width"] == o["width"]:
            return _elide(d, o, b, tops, keep_ops, redirect, stats)
        if bv == 1 and a["width"] == o["width"]:
            return _elide(d, o, a, tops, keep_ops, redirect, stats)
        return False

    if name == "div":
        a, b = args
        if cv(b) == 1 and a["width"] == o["width"]:
            return _elide(d, o, a, tops, keep_ops, redirect, stats)
        return False

    if name == "mod":
        if cv(args[1]) == 1:
            return _const(o, 0, tops, keep_ops, const_val, stats)
        return False

    if name in ("shl", "shr", "sar"):
        a, b = args
        bv = cv(b)
        if bv == 0 and a["width"] == o["width"]:
            return _elide(d, o, a, tops, keep_ops, redirect, stats)
        if bv is not None and bv >= a["width"] and name in ("shl", "shr"):
            return _const(o, 0, tops, keep_ops, const_val, stats)
        return False

    if name in ("eq", "ne", "lt", "le", "gt", "ge") and args[0]["id"] == args[1]["id"]:
        v = 1 if name in ("eq", "le", "ge") else 0
        return _const(o, v, tops, keep_ops, const_val, stats)

    if name == "logand":
        if cv(args[0]) == 0 or cv(args[1]) == 0:
            return _const(o, 0, tops, keep_ops, const_val, stats)
        return False

    if name == "logor":
        for a in args:
            k = cv(a)
            if k is not None and k != 0:
                return _const(o, 1, tops, keep_ops, const_val, stats)
        return False

    if name == "concat" and len(args) == 1 and args[0]["width"] == o["width"]:
        return _elide(d, o, args[0], tops, keep_ops, redirect, stats)

    if name == "replicate" and o.get("count") == 1 \
            and args[0]["width"] == o["width"]:
        return _elide(d, o, args[0], tops, keep_ops, redirect, stats)

    return False


def _run(d):
    stats = collections.Counter()
    by_id = util.op_map(d)
    tops = rewrite.top_vars(d)
    keep_ops = rewrite.driver_ops(d)
    const_val = {}
    for _ in range(8):
        redirect = {}
        changed = 0
        for o in d["ops"]:
            if rewrite.find(redirect, o["id"]) != o["id"]:
                continue
            if o["op"] == "const":
                const_val[o["id"]] = util.mask(util.const_int(o), o["width"])
                continue
            if not util.is_pure(o):
                continue
            vals = []
            for x in o.get("args", ()):
                x = rewrite.find(redirect, x)
                if x not in const_val:
                    vals = None
                    break
                vals.append(const_val[x])
            widths = [by_id[rewrite.find(redirect, x)]["width"]
                      for x in o.get("args", ())]
            if vals is not None and o.get("args"):
                v = eval_pure(o["op"], bool(o.get("signed")), o["width"],
                              vals, widths, o.get("lsb"), o.get("count"))
                if _const(o, v, tops, keep_ops, const_val, stats):
                    changed += 1
                    continue
            if _rule(d, o, by_id, const_val, tops, keep_ops, redirect, stats):
                changed += 1
                if o["op"] == "const":
                    const_val[o["id"]] = util.mask(util.const_int(o),
                                                   o["width"])
        rewrite.apply_redirects(d, redirect)
        if not changed:
            break
    return dict(stats)


@register
def fold(d):
    return _run(d)


@register
def simplify(d):
    return _run(d)
