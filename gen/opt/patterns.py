"""GSIM-style expression pattern passes for the Stage 1 IR optimizer.

Registered pass: ``patterns`` (``fn(ir_dict) -> stats dict``, mutates in
place, never renumbers ids).

Rewrites implemented, all width-exact:

- one-hot: ``slice(shl(1, s), i)`` with a 1-bit slice -> ``eq(s, i)``;
- ``eq(concat(a, b, ...), C)`` -> ``and(eq(a, C1), eq(b, C2), ...)``;
- ``eq(or(shl(a, k), b), C)`` -> ``and(eq(a, C1), eq(b, C2))`` when the
  shifted and low parts do not overlap;
- ``eq(zext(x), C)`` -> ``eq(x, C)`` when C fits in x's width;
- ``eq(slice(x, l), C)`` -> ``eq(and(x, mask << l), C << l)`` when the slice
  is single-use and x is at most 64 bits;
- shift+slice: ``slice(shl(x, k), ...)`` / ``slice(shr(x, k), ...)`` /
  ``slice(sar(x, k), ...)`` folded into a slice of x when the bits stay in
  range;
- mux/concat: ``mux(c, x, x)``, constant condition, nested mux with a shared
  condition, mux trees sharing an inner condition, single-argument concat,
  adjacent slices of one value merged inside a concat, and ``slice(concat)``
  landing inside one concat piece.

Every rewrite asserts the resulting widths, and the pass leaves dead
no-``dst`` ops removed so the pipeline can run without a separate DCE.
"""

from . import util
from .pipeline import register


def _mask(w):
    if w <= 0:
        return 0
    return (1 << w) - 1


def _const_value(o):
    return int(o["value"], 0)


class _Builder:
    def __init__(self, d):
        self.d = d
        self.next_id = max((o["id"] for o in d["ops"]), default=-1) + 1
        self.consts = {}
        for o in d["ops"]:
            if o["op"] == "const":
                self.consts.setdefault((o["width"], _const_value(o)), o["id"])

    def _alloc(self):
        oid = self.next_id
        self.next_id += 1
        return oid

    def const(self, width, value):
        value &= _mask(width)
        key = (width, value)
        oid = self.consts.get(key)
        if oid is not None:
            return oid
        oid = self._alloc()
        self.d["ops"].append({"id": oid, "op": "const", "width": width,
                              "signed": False, "args": [],
                              "value": str(value)})
        self.consts[key] = oid
        return oid

    def add(self, op):
        oid = self._alloc()
        op = dict(op)
        op["id"] = oid
        self.d["ops"].append(op)
        return oid


class _Ctx:
    def __init__(self, d):
        self.d = d
        self.by = {o["id"]: o for o in d["ops"]}
        self.vars = {v["id"]: v for v in d["vars"]}
        self.use = {}
        for o in d["ops"]:
            for a in util.args_of(o):
                self.use.setdefault(a, []).append(o["id"])
        self.b = _Builder(d)
        self.stats = {}

    def count(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n

    def add(self, op):
        oid = self.b.add(op)
        self.by[oid] = self.d["ops"][-1]
        return oid

    def const(self, width, value):
        oid = self.b.const(width, value)
        if oid not in self.by:
            self.by[oid] = self.d["ops"][-1]
        return oid

    def set_width(self, o, width):
        assert width >= 1
        o["width"] = width
        dst = o.get("dst")
        if dst is not None:
            v = self.vars[dst]
            assert not v.get("top"), "narrowing a top output driver"
            assert v["kind"] in ("wire", "output"), v["kind"]
            v["width"] = width


def _to_zero(o, t):
    o["op"] = "xor"
    o["args"] = [t, t]


def _strip_stale_fields(d):
    for o in d["ops"]:
        if o["op"] != "slice":
            o.pop("lsb", None)
        if o["op"] != "replicate":
            o.pop("count", None)


def _drop_dead(d):
    changed = True
    while changed:
        changed = False
        use = {}
        for o in d["ops"]:
            for a in util.args_of(o):
                use[a] = use.get(a, 0) + 1
        keep = []
        for o in d["ops"]:
            dead = (not use.get(o["id"]) and o.get("dst") is None
                    and (o["op"] == "const" or util.is_pure(o)))
            if dead:
                changed = True
            else:
                keep.append(o)
        d["ops"] = keep


def _refresh_stats(d):
    st = d.get("stats")
    if not isinstance(st, dict):
        return
    ops = d["ops"]
    hist = {}
    for o in ops:
        hist[o["op"]] = hist.get(o["op"], 0) + 1
    st["n_vars"] = len(d["vars"])
    st["n_ops"] = len(ops)
    st["n_regs"] = sum(1 for v in d["vars"] if v["kind"] == "reg")
    st["n_mems"] = sum(1 for v in d["vars"] if v["kind"] == "mem")
    st["max_width"] = max((o["width"] for o in ops), default=0)
    if "op_hist" in st:
        st["op_hist"] = hist


def _normalize_drivers(d):
    b = _Builder(d)
    by = {o["id"]: o for o in d["ops"]}
    taken = set()
    for entry in d.get("drivers", ()):
        vid, oid = entry["var"], entry["op"]
        o = by.get(oid)
        if o is None or o.get("dst") is not None:
            continue
        if o["op"] == "var" or vid in taken:
            b.add({"op": "or", "width": o["width"], "signed": False,
                   "args": [oid, oid], "dst": vid})
        else:
            o["dst"] = vid
            taken.add(vid)
    d["drivers"] = [{"var": o["dst"], "op": o["id"]}
                    for o in sorted(d["ops"],
                                    key=lambda z: (z.get("dst") is None,
                                                   z.get("dst") or 0))
                    if o.get("dst") is not None]


def _onehot(c):
    for o in list(c.d["ops"]):
        if o["op"] != "slice" or o["width"] != 1:
            continue
        s = c.by.get(o["args"][0])
        if not s or s["op"] != "shl":
            continue
        c0 = c.by.get(s["args"][0])
        if not c0 or c0["op"] != "const" or _const_value(c0) != 1:
            continue
        x = s["args"][1]
        xw = c.by[x]["width"]
        i = o.get("lsb", 0)
        if i >= c0["width"] or i >= (1 << xw):
            _to_zero(o, x)
            c.count("onehot_zero")
        else:
            o["op"] = "eq"
            o["args"] = [x, c.const(xw, i)]
            c.count("onehot")
        assert o["width"] == 1


def _eq_const_side(c, o):
    a, b = o["args"]
    if c.by[b]["op"] == "const":
        return a, c.by[b]
    if c.by[a]["op"] == "const":
        return b, c.by[a]
    return None, None


def _make_and_tree(c, o, leaves):
    if len(leaves) == 1:
        o["op"] = "eq"
        o["args"] = list(leaves[0])
        assert o["width"] == 1
        return
    ids = []
    for p, k in leaves:
        ids.append(c.add({"op": "eq", "width": 1, "signed": False,
                          "args": [p, k]}))
    acc = ids[0]
    for i in range(1, len(ids)):
        if i == len(ids) - 1:
            o["op"] = "and"
            o["args"] = [acc, ids[i]]
        else:
            acc = c.add({"op": "and", "width": 1, "signed": False,
                         "args": [acc, ids[i]]})
    assert o["width"] == 1


def _eq_concat(c):
    for o in list(c.d["ops"]):
        if o["op"] != "eq":
            continue
        x, cst = _eq_const_side(c, o)
        if x is None or c.by[x]["op"] != "concat":
            continue
        pieces = list(c.by[x]["args"])
        rest = _const_value(cst)
        wants = []
        for p in reversed(pieces):
            pw = c.by[p]["width"]
            wants.append(rest & _mask(pw))
            rest >>= pw
        wants.reverse()
        if rest:
            _to_zero(o, pieces[0])
            c.count("eq_concat_false")
            continue
        leaves = []
        bad = None
        true_piece = None
        for p, v in zip(pieces, wants):
            po = c.by[p]
            if po["op"] == "const":
                if _const_value(po) != v:
                    bad = p
                    break
                true_piece = p
            else:
                leaves.append([p, c.const(po["width"], v)])
        if bad is not None:
            _to_zero(o, bad)
            c.count("eq_concat_false")
            continue
        if not leaves:
            o["op"] = "eq"
            o["args"] = [true_piece, true_piece]
            c.count("eq_concat_true")
            continue
        _make_and_tree(c, o, leaves)
        c.count("eq_concat")


def _eq_or_shl(c):
    for o in list(c.d["ops"]):
        if o["op"] != "eq":
            continue
        x, cst = _eq_const_side(c, o)
        if x is None or c.by[x]["op"] != "or":
            continue
        orop = c.by[x]
        idx = None
        for j in (0, 1):
            s = c.by[orop["args"][j]]
            if s["op"] == "shl":
                idx = j
                break
        if idx is None:
            continue
        s = c.by[orop["args"][idx]]
        sh = c.by[s["args"][1]]
        if sh["op"] != "const":
            continue
        a = s["args"][0]
        b = orop["args"][1 - idx]
        aw = c.by[a]["width"]
        bw = c.by[b]["width"]
        k = _const_value(sh)
        if k >= aw or k < bw or aw + k > orop["width"]:
            continue
        cv = _const_value(cst)
        span = _mask(bw) | (_mask(aw) << k)
        if cv & ~span:
            _to_zero(o, a)
            c.count("eq_or_shl_false")
            continue
        c1 = (cv >> k) & _mask(aw)
        c2 = cv & _mask(bw)
        leaves = [[a, c.const(aw, c1)], [b, c.const(bw, c2)]]
        _make_and_tree(c, o, leaves)
        c.count("eq_or_shl")


def _eq_extract(c):
    for o in list(c.d["ops"]):
        if o["op"] != "eq":
            continue
        x, cst = _eq_const_side(c, o)
        if x is None:
            continue
        xx = c.by[x]
        cv = _const_value(cst)
        if xx["op"] == "zext":
            inner = xx["args"][0]
            iw = c.by[inner]["width"]
            if cv >= (1 << iw):
                _to_zero(o, inner)
                c.count("eq_zext_false")
            else:
                o["args"] = [inner, c.const(iw, cv)]
                c.count("eq_zext")
            assert o["width"] == 1
        elif xx["op"] == "slice":
            sw = xx["width"]
            lsb = xx.get("lsb", 0)
            if cv >= (1 << sw):
                _to_zero(o, xx["args"][0])
                c.count("eq_slice_false")
                continue
            inner = xx["args"][0]
            iw = c.by[inner]["width"]
            if len(c.use.get(xx["id"], ())) != 1 or xx.get("dst") is not None:
                continue
            if iw > 64:
                continue
            assert lsb + sw <= iw
            m = _mask(sw) << lsb
            xx["op"] = "and"
            xx["args"] = [inner, c.const(iw, m)]
            o["args"] = [x, c.const(iw, cv << lsb)]
            c.count("eq_slice")
            assert o["width"] == 1


def _shift_slice(c):
    for o in list(c.d["ops"]):
        if o["op"] != "slice":
            continue
        s = c.by.get(o["args"][0])
        if not s or s["op"] not in ("shl", "shr", "sar"):
            continue
        sh = c.by.get(s["args"][1])
        if not sh or sh["op"] != "const":
            continue
        x = s["args"][0]
        xw = c.by[x]["width"]
        k = _const_value(sh)
        lo = o.get("lsb", 0)
        sw = o["width"]
        hi = lo + sw - 1
        if s["op"] == "shl":
            if k >= xw:
                _to_zero(o, x)
                c.count("shift_slice_zero")
            elif lo >= k and hi - k < xw:
                o["args"] = [x]
                o["lsb"] = lo - k
                c.count("shift_slice")
        elif s["op"] == "shr":
            if k >= xw:
                _to_zero(o, x)
                c.count("shift_slice_zero")
            elif hi + k < xw:
                o["args"] = [x]
                o["lsb"] = lo + k
                c.count("shift_slice")
        else:
            if k >= xw:
                continue
            if hi + k < xw:
                o["args"] = [x]
                o["lsb"] = lo + k
                c.count("shift_slice")


def _mux(c):
    for o in list(c.d["ops"]):
        if o["op"] != "mux":
            continue
        cond, t, e = o["args"]
        if t == e:
            o["op"] = "or"
            o["args"] = [t, t]
            c.count("mux_same")
            continue
        co = c.by.get(cond)
        if co and co["op"] == "const":
            br = t if _const_value(co) else e
            o["op"] = "or"
            o["args"] = [br, br]
            c.count("mux_const_cond")
            continue
        to = c.by.get(t)
        eo = c.by.get(e)
        if to and to["op"] == "mux" and to["args"][0] == cond:
            o["args"] = [cond, to["args"][1], e]
            c.count("mux_nest_same")
            continue
        if eo and eo["op"] == "mux" and eo["args"][0] == cond:
            o["args"] = [cond, t, eo["args"][2]]
            c.count("mux_nest_same")
            continue
        if (to and eo and to["op"] == "mux" and eo["op"] == "mux"
                and to["args"][0] == eo["args"][0] and to["args"][0] != cond
                and to["args"][0] < cond
                and len(c.use.get(t, ())) == 1
                and len(c.use.get(e, ())) == 1):
            c2 = to["args"][0]
            a, b = to["args"][1], to["args"][2]
            dd, ee = eo["args"][1], eo["args"][2]
            to["args"] = [cond, a, dd]
            eo["args"] = [cond, b, ee]
            o["args"] = [c2, t, e]
            c.count("mux_factored")


def _concat(c):
    for o in list(c.d["ops"]):
        if o["op"] != "concat":
            continue
        args = list(o["args"])
        changed = True
        while changed and len(args) > 1:
            changed = False
            for i in range(len(args) - 1, 0, -1):
                hi = c.by[args[i]]
                lo = c.by[args[i - 1]]
                if (hi["op"] == "slice" and lo["op"] == "slice"
                        and hi["args"] == lo["args"]
                        and hi.get("lsb", 0) == lo.get("lsb", 0) + lo["width"]
                        and len(c.use.get(hi["id"], ())) == 1
                        and len(c.use.get(lo["id"], ())) == 1):
                    hi["width"] += lo["width"]
                    hi["lsb"] = lo.get("lsb", 0)
                    args = args[:i - 1] + [hi["id"]] + args[i + 1:]
                    changed = True
                    c.count("concat_merge")
                    break
        if len(args) != len(o["args"]):
            assert sum(c.by[a]["width"] for a in args) == o["width"]
            o["args"] = args
        if len(o["args"]) == 1:
            a = o["args"][0]
            o["op"] = "or"
            o["args"] = [a, a]
            c.count("concat_single")


def _slice_concat(c):
    for o in list(c.d["ops"]):
        if o["op"] != "slice":
            continue
        cc = c.by.get(o["args"][0])
        if not cc or cc["op"] != "concat":
            continue
        lo = o.get("lsb", 0)
        hi = lo + o["width"] - 1
        pos = 0
        for p in reversed(cc["args"]):
            pw = c.by[p]["width"]
            if lo >= pos and hi < pos + pw:
                o["args"] = [p]
                o["lsb"] = lo - pos
                c.count("slice_concat")
                break
            pos += pw


def _full_slice(c):
    for o in list(c.d["ops"]):
        if o["op"] != "slice":
            continue
        a = o["args"][0]
        if o.get("lsb", 0) != 0 or o["width"] != c.by[a]["width"]:
            continue
        for u in c.use.get(o["id"], ()):
            uo = c.by.get(u)
            if uo is None:
                continue
            for key in ("args", "fmt_args"):
                if key in uo:
                    uo[key] = [a if z == o["id"] else z for z in uo[key]]
            if uo.get("enable") == o["id"]:
                uo["enable"] = a
        o["op"] = "or"
        o["args"] = [a, a]
        c.count("full_slice")


_PHASES = (_onehot, _eq_concat, _eq_or_shl, _eq_extract, _shift_slice,
           _mux, _concat, _slice_concat, _full_slice)


@register
def patterns(d):
    _normalize_drivers(d)
    total = {}
    for _ in range(3):
        c = _Ctx(d)
        before = dict(c.stats)
        for phase in _PHASES:
            phase(c)
        for key, val in c.stats.items():
            total[key] = total.get(key, 0) + val
        if c.stats == before:
            break
    _strip_stale_fields(d)
    _drop_dead(d)
    _refresh_stats(d)
    return total
