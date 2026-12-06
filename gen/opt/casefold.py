"""Case-lowering normalization for the Stage 1 IR.

Recognizes the mux chains produced by Verilog ``case``/``casez`` lowering when
every select is ``eq(x, const)``.  An identity chain -- the value selected for
every reachable ``x`` is ``x`` itself -- is replaced by ``x``; a single
``mux(eq(x, c), 1, 0)`` becomes ``eq`` (and ``0, 1`` becomes ``ne``).
"""

import collections

from . import rewrite
from . import util
from .pipeline import register


def _const_val(o):
    return int(o["value"], 0)


def _eq_const(by, oid):
    o = by.get(oid)
    if o is None or o["op"] != "eq":
        return None
    a, b = o["args"]
    if by[b]["op"] == "const":
        return a, _const_val(by[b])
    if by[a]["op"] == "const":
        return b, _const_val(by[a])
    return None


def _chain(by, root):
    pairs = []
    nodes = []
    x = None
    cur = root
    while True:
        o = by.get(cur)
        if o is None or o["op"] != "mux":
            break
        info = _eq_const(by, o["args"][0])
        if info is None:
            break
        xx, c = info
        if x is None:
            x = xx
        elif xx != x:
            break
        pairs.append((c, o["args"][1]))
        nodes.append((cur, o["args"][0]))
        cur = o["args"][2]
    if not pairs:
        return None
    return x, pairs, cur, nodes


def _identity(by, x, pairs, default):
    w = by[x]["width"]
    if w <= 0 or w > 12:
        return False
    covered = {}
    for c, v in pairs:
        if c < 0 or c >= (1 << w) or c in covered:
            return False
        vo = by[v]
        if vo["op"] != "const" or _const_val(vo) != c or vo["width"] != w:
            return False
        covered[c] = v
    if len(covered) == (1 << w):
        return True
    if len(covered) != (1 << w) - 1:
        return False
    missing = next(i for i in range(1 << w) if i not in covered)
    do = by[default]
    return (do["op"] == "const" and _const_val(do) == missing
            and do["width"] == w)


def _rewrite(by, uses, oid, src):
    for uid in uses.get(oid, ()):
        o = by[uid]
        args = o.get("args")
        if args:
            for i, a in enumerate(args):
                if a == oid:
                    args[i] = src
        fa = o.get("fmt_args")
        if fa:
            for i, a in enumerate(fa):
                if a == oid:
                    fa[i] = src
        if o.get("enable") == oid:
            o["enable"] = src


def _protect(o, src):
    o["op"] = "or"
    o["args"] = [src, src]
    o["signed"] = False
    o.pop("lsb", None)
    o.pop("count", None)


def _apply(d, by, uses, keep, tops, cand, claimed, stats):
    root, x, pairs, default, nodes, kind = cand
    ids = [mid for mid, _ in nodes] + [cid for _, cid in nodes]
    if any(i in claimed for i in ids):
        return False
    root_op = by[root]
    protected = root in keep or root_op.get("dst") in tops
    for mid, cid in nodes:
        if mid != root and len(uses.get(mid, ())) != 1:
            return False
        if mid != root and (mid in keep or by[mid].get("dst") in tops):
            return False
        if cid in keep or by[cid].get("dst") in tops:
            return False
    if kind == "small":
        if len(pairs) != 1 or len(nodes) != 1:
            return False
        c, v = pairs[0]
        t = by[v]
        e = by[default]
        if t["op"] != "const" or e["op"] != "const":
            return False
        tv = _const_val(t)
        ev = _const_val(e)
        if {tv, ev} != {0, 1}:
            return False
        cid = nodes[0][1]
        if len(uses.get(cid, ())) != 1:
            return False
        if tv == 0:
            by[cid]["op"] = "ne"
        stats["small"] += 1
        if protected:
            _protect(root_op, cid)
            claimed.add(root)
        else:
            _rewrite(by, uses, root, cid)
            claimed.add(root)
            claimed.add(cid)
            d.setdefault("_casefold_dead", []).extend([root])
        return True
    w = by[x]["width"]
    if root_op["width"] != w:
        return False
    if any(by[mid]["width"] != w for mid, _ in nodes):
        return False
    stats["identity"] += 1
    if protected:
        _protect(root_op, x)
        claimed.add(root)
        claimed.update(cid for _, cid in nodes)
        claimed.update(mid for mid, _ in nodes if mid != root)
        for mid, cid in nodes:
            if mid != root:
                d.setdefault("_casefold_dead", []).append(mid)
            d.setdefault("_casefold_dead", []).append(cid)
    else:
        _rewrite(by, uses, root, x)
        claimed.update(ids)
        d.setdefault("_casefold_dead", []).extend(ids)
    return True


@register
def casefold(d):
    stats = collections.Counter()
    for _ in range(8):
        by = util.op_map(d)
        uses = util.uses(d)
        keep = rewrite.driver_ops(d)
        tops = rewrite.top_vars(d)
        claimed = set()
        d["_casefold_dead"] = []
        for o in list(d["ops"]):
            if o["op"] != "mux" or o["id"] not in by:
                continue
            ch = _chain(by, o["id"])
            if ch is None:
                continue
            x, pairs, default, nodes = ch
            if _identity(by, x, pairs, default):
                kind = "identity"
            else:
                kind = "small"
            _apply(d, by, uses, keep, tops,
                   (o["id"], x, pairs, default, nodes, kind), claimed, stats)
        dead = d.pop("_casefold_dead")
        if dead:
            deadset = set(dead)
            d["ops"] = [o for o in d["ops"] if o["id"] not in deadset]
            alive = {o["id"] for o in d["ops"]}
            d["drivers"] = [e for e in d.get("drivers", ())
                            if e["op"] in alive]
        if not stats:
            break
        if not dead:
            break
    return dict(stats)
