"""Used-bits analysis and wide-value narrowing for the Stage 1 IR optimizer.

Registered pass: ``bits`` (``fn(ir_dict) -> stats dict``, mutates in place,
never renumbers ids).

The analysis propagates, from every observable sink back to the sources, the
bit mask of each op result that a consumer can actually observe.  Sinks are
top-output drivers, ``reg_next`` (full register width), ``mem_write`` (address,
data and enable), ``fwrite``/``display`` format arguments and enables.  The
transfer functions are conservative per op: bitwise ops pass the mask
through, add/sub/mul close it downward (carry), compares and reductions ask
for the whole operand, shifts move the mask by the constant amount, concat and
replicate remap it per piece, and mux passes it to both branches.

The narrowing phase then rewrites any op wider than 64 bits whose observed
bits fit in fewer 64-bit lanes.  An op is only narrowed when the low bits of
the result are a function of the low bits of its operands (the per-arg masks
are checked), its consumers stay well-formed, and every operand that cannot be
narrowed is replaced by an explicit ``slice``.  ``concat`` is trimmed from the
most-significant end only, so bit positions of the kept pieces never move.
``replicate``, ``var``, ``mem_read``, ``reg_next``, ``mem_write`` and side
effects are never narrowed.  If a rewrite cannot be proven exact it is
skipped.
"""

from . import util
from .pipeline import register
from .patterns import (_Builder, _const_value, _drop_dead, _mask,
                       _normalize_drivers, _refresh_stats, _strip_stale_fields)


_NO_NARROW = frozenset((
    "var", "mem_read", "reg_next", "mem_write", "fwrite", "display",
    "finish", "unsupported"))


def _full(w):
    return _mask(w)


def _prefix(m):
    if m == 0:
        return 0
    return _mask(m.bit_length())


def _arg_needs(o, u, by):
    name = o["op"]
    args = o.get("args", ())
    out = [0] * len(args)

    def g(i):
        return by[args[i]]

    if name in ("const", "var"):
        pass
    elif name == "mem_read":
        out[0] |= _full(g(0)["width"])
    elif name == "not":
        out[0] |= u
    elif name == "neg":
        out[0] |= _prefix(u)
    elif name in ("and", "or", "xor"):
        x, y = g(0), g(1)
        if x["op"] == "const" and y["op"] == "const":
            pass
        elif x["op"] == "const":
            cv = _const_value(x)
            out[1] |= u & cv if name == "and" else (u & ~cv if name == "or" else u)
        elif y["op"] == "const":
            cv = _const_value(y)
            out[0] |= u & cv if name == "and" else (u & ~cv if name == "or" else u)
        else:
            out[0] |= u
            out[1] |= u
    elif name in ("add", "sub", "mul"):
        out[0] |= _prefix(u)
        out[1] |= _prefix(u)
    elif name in ("div", "mod"):
        out[0] |= _full(g(0)["width"])
        out[1] |= _full(g(1)["width"])
    elif name == "shl":
        x, s = g(0), g(1)
        if s["op"] == "const":
            cv = _const_value(s)
            if cv < x["width"]:
                out[0] |= u >> cv
        else:
            out[0] |= _prefix(u)
            out[1] |= _full(s["width"])
    elif name in ("shr", "sar"):
        x, s = g(0), g(1)
        if s["op"] == "const":
            cv = _const_value(s)
            out[0] |= (u << cv) & _full(x["width"])
            if name == "sar" and u >> max(0, x["width"] - cv):
                out[0] |= 1 << (x["width"] - 1)
        else:
            out[0] |= _full(x["width"])
            out[1] |= _full(s["width"])
    elif name in ("eq", "ne", "lt", "le", "gt", "ge", "logand", "logor"):
        out[0] |= _full(g(0)["width"])
        out[1] |= _full(g(1)["width"])
    elif name == "lognot":
        out[0] |= _full(g(0)["width"])
    elif name in ("redand", "redor", "redxor"):
        out[0] |= _full(g(0)["width"])
    elif name == "mux":
        out[0] |= _full(g(0)["width"])
        out[1] |= u
        out[2] |= u
    elif name == "concat":
        lo = 0
        for i in range(len(args) - 1, -1, -1):
            w = g(i)["width"]
            out[i] |= (u >> lo) & _full(w)
            lo += w
    elif name == "slice":
        out[0] |= (u << o.get("lsb", 0)) & _full(g(0)["width"])
    elif name == "zext":
        out[0] |= u & _full(g(0)["width"])
    elif name == "sext":
        aw = g(0)["width"]
        out[0] |= u & _full(aw)
        if u >> aw:
            out[0] |= 1 << (aw - 1)
    elif name == "replicate":
        aw = g(0)["width"]
        m = 0
        for r in range(o.get("count", 1)):
            m |= (u >> (r * aw)) & _full(aw)
        out[0] |= m
    return out


def _compute_need(d):
    by = {o["id"]: o for o in d["ops"]}
    varmap = {v["id"]: v for v in d["vars"]}
    outputs = set(d.get("outputs", ()))
    need = {oid: 0 for oid in by}
    queue = []

    def require(oid, mask):
        if oid not in need:
            return
        mask &= _full(by[oid]["width"])
        if mask & ~need[oid]:
            need[oid] |= mask
            queue.append(oid)

    for o in d["ops"]:
        name = o["op"]
        if name == "reg_next":
            require(o["args"][0], _full(varmap[o["reg"]]["width"]))
        elif name == "mem_write":
            require(o["args"][0], _full(by[o["args"][0]]["width"]))
            require(o["args"][1], _full(varmap[o["mem"]]["width"]))
            require(o["args"][2], _full(by[o["args"][2]]["width"]))
        elif name in ("fwrite", "display"):
            for a in o.get("fmt_args", ()):
                require(a, _full(by[a]["width"]))
            if o.get("enable") is not None:
                require(o["enable"], _full(by[o["enable"]]["width"]))
        if o.get("dst") is not None and o["dst"] in outputs:
            require(o["id"], _full(o["width"]))

    while queue:
        oid = queue.pop()
        o = by[oid]
        u = need[oid]
        if u == 0:
            continue
        masks = _arg_needs(o, u, by)
        for i, a in enumerate(o.get("args", ())):
            if masks[i]:
                require(a, masks[i])
    return need


def _lane_hist(ops):
    hist = {}
    for o in ops:
        lanes = (o["width"] + 63) // 64
        hist[lanes] = hist.get(lanes, 0) + 1
    return dict(sorted(hist.items()))


class _Narrower:
    def __init__(self, d, need):
        self.d = d
        self.need = need
        self.by = {o["id"]: o for o in d["ops"]}
        self.vars = {v["id"]: v for v in d["vars"]}
        self.b = _Builder(d)
        self.use = {}
        for o in d["ops"]:
            for a in util.args_of(o):
                self.use.setdefault(a, []).append(o["id"])
        self.slice_cache = {}
        self.stats = {}

    def count(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n

    def slice_of(self, a, w):
        ao = self.by[a]
        if w >= ao["width"]:
            return a
        key = (a, w)
        oid = self.slice_cache.get(key)
        if oid is not None:
            return oid
        if ao["op"] == "const":
            oid = self.b.const(w, _const_value(ao))
        else:
            oid = self.b.add({"op": "slice", "width": w, "signed": False,
                              "lsb": 0, "args": [a]})
            self.by[oid] = self.d["ops"][-1]
        self.slice_cache[key] = oid
        return oid

    def set_width(self, o, w):
        assert w >= 1
        o["width"] = w
        dst = o.get("dst")
        if dst is not None:
            self.vars[dst]["width"] = w

    def consumers_ok(self, o, k):
        for cid in self.use.get(o["id"], ()):
            co = self.by.get(cid)
            if co is None:
                continue
            name = co["op"]
            if name in ("concat", "replicate"):
                return False
            if name == "slice" and co.get("lsb", 0) + co["width"] > k:
                return False
            if name in ("zext", "sext") and k > co["width"]:
                return False
        return True

    def narrow_concat(self, o, k):
        kept = []
        acc = 0
        for p in reversed(o["args"]):
            pw = self.by[p]["width"]
            if acc >= k:
                break
            if acc + pw <= k:
                kept.append(p)
                acc += pw
            else:
                kept.append(self.slice_of(p, k - acc))
                acc = k
                break
        kept.reverse()
        if acc < o["width"]:
            assert sum(self.by[a]["width"] for a in kept) == acc
            o["args"] = kept
            self.set_width(o, acc)
            self.count("concat_trimmed")

    def run(self):
        for o in reversed(list(self.d["ops"])):
            w = o["width"]
            if w <= 64 or o["op"] in _NO_NARROW:
                continue
            u = self.need.get(o["id"], 0)
            if u == 0:
                continue
            k = u.bit_length()
            if k >= w:
                continue
            if (w + 63) // 64 <= (k + 63) // 64:
                continue
            dst = o.get("dst")
            if dst is not None:
                v = self.vars[dst]
                if v.get("top") or v["kind"] not in ("wire", "output"):
                    continue
            if not self.consumers_ok(o, k):
                continue
            if o["op"] == "replicate":
                continue
            if o["op"] == "concat":
                self.narrow_concat(o, k)
                continue
            masks = _arg_needs(o, u, self.by)
            limit = 64 if k <= 64 else (128 if k <= 128 else 1 << 30)
            plans = []
            ok = True
            for i, a in enumerate(o.get("args", ())):
                ao = self.by[a]
                am = masks[i] & _full(ao["width"])
                if ao["op"] == "const":
                    tw = max(1, am.bit_length())
                    if tw < ao["width"]:
                        plans.append(("const", i, tw,
                                      _const_value(ao) & _mask(tw)))
                    continue
                if ao["width"] <= k:
                    continue
                if am.bit_length() <= limit:
                    plans.append(("slice", i, a, max(1, am.bit_length())))
                else:
                    ok = False
                    break
            if not ok:
                continue
            for kind, i, *rest in plans:
                if kind == "const":
                    tw, val = rest
                    o["args"][i] = self.b.const(tw, val)
                    self.count("const_args")
                else:
                    a, sw = rest
                    o["args"][i] = self.slice_of(a, sw)
                    self.count("sliced_args")
            self.set_width(o, k)
            self.count("narrowed")
            if k <= 64:
                self.count("narrowed_to_64")
            elif k <= 128:
                self.count("narrowed_to_128")
            else:
                self.count("narrowed_deeper")


def _identity_cleanup(d):
    by = {o["id"]: o for o in d["ops"]}
    use = {}
    for o in d["ops"]:
        for a in util.args_of(o):
            use.setdefault(a, []).append(o["id"])
    for o in list(d["ops"]):
        name = o["op"]
        a = o["args"][0] if o.get("args") else None
        ident = False
        if a is not None:
            if name == "slice" and o.get("lsb", 0) == 0 \
                    and o["width"] == by[a]["width"]:
                ident = True
            elif name in ("zext", "sext") and o["width"] == by[a]["width"]:
                ident = True
            elif name == "concat" and len(o["args"]) == 1:
                ident = True
        if not ident:
            continue
        for cid in use.get(o["id"], ()):
            co = by.get(cid)
            if co is None:
                continue
            for key in ("args", "fmt_args"):
                if key in co:
                    co[key] = [a if z == o["id"] else z for z in co[key]]
            if co.get("enable") == o["id"]:
                co["enable"] = a
        o["op"] = "or"
        o["args"] = [a, a]


@register
def bits(d):
    _normalize_drivers(d)
    ops_before = list(d["ops"])
    wide_before = sum(1 for o in ops_before if o["width"] > 64)
    vwide_before = sum(1 for o in ops_before if o["width"] > 128)
    max_before = max((o["width"] for o in ops_before), default=0)
    lanes_before = _lane_hist(ops_before)

    need = _compute_need(d)
    n = _Narrower(d, need)
    n.run()
    _identity_cleanup(d)
    _strip_stale_fields(d)
    _drop_dead(d)
    _refresh_stats(d)

    wide_after = sum(1 for o in d["ops"] if o["width"] > 64)
    vwide_after = sum(1 for o in d["ops"] if o["width"] > 128)
    max_after = max((o["width"] for o in d["ops"]), default=0)
    stats = dict(n.stats)
    stats.update({
        "wide_before": wide_before,
        "wide_after": wide_after,
        "very_wide_before": vwide_before,
        "very_wide_after": vwide_after,
        "max_width_before": max_before,
        "max_width_after": max_after,
        "lanes_before": lanes_before,
        "lanes_after": _lane_hist(d["ops"]),
    })
    return stats
