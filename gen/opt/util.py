"""Shared helpers for Stage 1 IR passes.

The optimizer works on the raw v1 IR dict.  ``rebuild`` is the only function
allowed to renumber ops/vars; every pass should otherwise preserve ids and call
``rebuild`` once at the end of the pipeline.
"""

import json

SIDE_EFFECT_OPS = frozenset(
    ("mem_write", "fwrite", "display", "finish", "unsupported"))
SOURCE_OPS = frozenset(("const", "var", "mem_read"))
NON_VALUE_OPS = frozenset(("reg_next",) + tuple(SIDE_EFFECT_OPS))


def load(path):
    with open(path, "r") as f:
        return json.load(f)


def save(path, d):
    with open(path, "w") as f:
        json.dump(d, f, separators=(",", ":"))
        f.write("\n")


def ops(d):
    return d["ops"]


def vars_(d):
    return d["vars"]


def op_map(d):
    return {o["id"]: o for o in d["ops"]}


def var_map(d):
    return {v["id"]: v for v in d["vars"]}


def args_of(o):
    out = list(o.get("args", ()))
    out.extend(o.get("fmt_args", ()))
    if o.get("enable") is not None:
        out.append(o["enable"])
    return out


def uses(d):
    """op id -> list of consumer op ids, in op order."""
    out = {}
    for o in d["ops"]:
        for a in args_of(o):
            out.setdefault(a, []).append(o["id"])
    return out


def const_int(o):
    return int(o["value"], 0)


def mask(value, width):
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def is_pure(o):
    return (o["op"] not in SOURCE_OPS and o["op"] not in NON_VALUE_OPS
            and o["op"] != "unsupported")


def width_class(width):
    if width <= 64:
        return 0
    if width <= 128:
        return 1
    return 2


def _topo_order(d):
    by_id = op_map(d)
    index = {o["id"]: i for i, o in enumerate(d["ops"])}
    indeg = {oid: 0 for oid in by_id}
    succ = {oid: [] for oid in by_id}
    for o in d["ops"]:
        for a in args_of(o):
            if a not in by_id:
                raise ValueError("op %d references missing arg %d"
                                 % (o["id"], a))
            indeg[o["id"]] += 1
            succ[a].append(o["id"])
    ready = sorted((index[oid], oid) for oid, n in indeg.items() if n == 0)
    order = []
    import heapq
    heapq.heapify(ready)
    while ready:
        _, oid = heapq.heappop(ready)
        order.append(oid)
        for s in succ[oid]:
            indeg[s] -= 1
            if indeg[s] == 0:
                heapq.heappush(ready, (index[s], s))
    if len(order) != len(by_id):
        raise ValueError("IR is not a DAG")
    return order


def rebuild(d, drop_unused_vars=False):
    """Renumber ops in topological order and rewrite every id reference.

    Args always refer to earlier ops after this.  ``drivers`` is recomputed and
    must stay a bijection from driven var to op.
    """
    order = _topo_order(d)
    old_ops = op_map(d)
    op_renum = {old: new for new, old in enumerate(order)}
    new_ops = []
    for new, old in enumerate(order):
        o = dict(old_ops[old])
        o["id"] = new
        for key in ("args", "fmt_args"):
            if key in o:
                o[key] = [op_renum[a] for a in o[key]]
        if o.get("enable") is not None:
            o["enable"] = op_renum[o["enable"]]
        new_ops.append(o)
    d["ops"] = new_ops

    vrenum = None
    if drop_unused_vars:
        used = set()
        for o in new_ops:
            for key in ("dst", "var", "reg", "mem"):
                if o.get(key) is not None:
                    used.add(o[key])
        used.update(d.get("outputs", ()))
        tops = {v["id"] for v in d["vars"] if v.get("top")}
        used.update(tops)
        keep = [v for v in d["vars"] if v["id"] in used]
        vrenum = {v["id"]: new for new, v in enumerate(keep)}
        for v in keep:
            v["id"] = vrenum[v["id"]]
        for o in new_ops:
            for key in ("dst", "var", "reg", "mem"):
                if o.get(key) is not None:
                    o[key] = vrenum[o[key]]
        d["outputs"] = [vrenum[x] for x in d.get("outputs", ())]
        d["vars"] = keep

    old_drivers = {x["var"]: x["op"] for x in d.get("drivers", ())}
    drivers = {}
    for o in new_ops:
        if o.get("dst") is not None:
            if o["dst"] in drivers:
                raise ValueError("var %d has two drivers" % o["dst"])
            drivers[o["dst"]] = o["id"]
    kept = {v["id"] for v in d["vars"]}
    for vid, oid in old_drivers.items():
        if oid not in op_renum:
            continue
        nv = vrenum[vid] if vrenum is not None and vid in vrenum else vid
        if nv in kept and nv not in drivers:
            drivers[nv] = op_renum[oid]
    d["drivers"] = [{"var": v, "op": drivers[v]}
                    for v in sorted(drivers)]
    d["version"] = 1
    return d


def validate(d):
    """Minimal invariant check independent of the extractor's validator."""
    vids = {v["id"] for v in d["vars"]}
    by_id = {}
    for o in d["ops"]:
        oid = o["id"]
        if oid in by_id:
            raise ValueError("duplicate op id %d" % oid)
        for a in args_of(o):
            if a not in by_id:
                raise ValueError("op %d arg %d is not earlier" % (oid, a))
        for key in ("dst", "var", "reg", "mem"):
            if o.get(key) is not None and o[key] not in vids:
                raise ValueError("op %d bad %s %d" % (oid, key, o[key]))
        by_id[oid] = o
    if len(by_id) != len(d["ops"]):
        raise ValueError("dense op ids expected")
    for v in d["outputs"]:
        if v not in vids:
            raise ValueError("output %d missing" % v)
    return True
