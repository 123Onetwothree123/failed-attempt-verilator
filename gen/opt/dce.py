"""Dead-code elimination and unused-variable dropping."""

import collections

from . import rewrite
from . import util
from .pipeline import register


@register
def dce(d):
    stats = collections.Counter()
    tops = rewrite.top_vars(d)
    keep_ops = rewrite.driver_ops(d)
    remaining = collections.Counter()
    for o in d["ops"]:
        for a in util.args_of(o):
            remaining[a] += 1
    dead = set()
    for o in reversed(d["ops"]):
        oid = o["id"]
        if remaining[oid]:
            continue
        if oid in keep_ops:
            continue
        if o.get("dst") is not None and o["dst"] in tops:
            continue
        if not (util.is_pure(o) or o["op"] in ("const", "var", "mem_read")):
            continue
        dead.add(oid)
        stats["dead_" + o["op"]] += 1
        for a in util.args_of(o):
            remaining[a] -= 1
    if dead:
        d["ops"] = [o for o in d["ops"] if o["id"] not in dead]
    n_ops = len(d["ops"])
    n_vars = len(d["vars"])
    util.rebuild(d, drop_unused_vars=True)
    stats["ops"] = n_ops
    stats["vars_dropped"] = n_vars - len(d["vars"])
    hist = collections.Counter(o["op"] for o in d["ops"])
    st = d.setdefault("stats", {})
    st["n_ops"] = len(d["ops"])
    st["n_vars"] = len(d["vars"])
    st["n_regs"] = sum(1 for v in d["vars"] if v["kind"] == "reg")
    st["n_mems"] = sum(1 for v in d["vars"] if v["kind"] == "mem")
    st["op_hist"] = dict(hist)
    return dict(stats)
