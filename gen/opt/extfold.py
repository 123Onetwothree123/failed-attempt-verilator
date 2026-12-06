"""Zero-extension folding for the Stage 1 IR.

A ``zext`` changes the width of a value but not the integer value.  Any
consumer that observes the value rather than the declared width can read the
narrow source directly.  The pass redirects those uses; a ``zext`` left with no
observing use is removed.
"""

import collections

from . import rewrite
from . import util
from .pipeline import register

_BOTH = frozenset((
    "add", "sub", "mul", "and", "or", "xor", "eq", "ne", "logand", "logor",
    "lognot", "redor", "redxor", "not", "neg", "mux",
    "reg_next", "mem_read", "mem_write", "fwrite", "display",
))
_SHIFT = frozenset(("shl", "shr", "sar"))


def _safe(o, index, arg_width):
    name = o["op"]
    if name in _BOTH:
        return True
    if name in ("div", "mod", "lt", "le", "gt", "ge"):
        return not o.get("signed")
    if name == "redand":
        return arg_width == 1
    if name in _SHIFT:
        return index == 1
    if name == "slice":
        return index == 0 and o.get("lsb", 0) + o["width"] <= arg_width
    return False


def _remaining(o, zid):
    n = 0
    args = o.get("args")
    if args:
        n += sum(1 for a in args if a == zid)
    fa = o.get("fmt_args")
    if fa:
        n += sum(1 for a in fa if a == zid)
    if o.get("enable") == zid:
        n += 1
    return n


@register(default=False)
def extfold(d):
    stats = collections.Counter()
    keep = rewrite.driver_ops(d)
    tops = rewrite.top_vars(d)
    for _ in range(8):
        by = util.op_map(d)
        uses = util.uses(d)
        dead = []
        for z in list(d["ops"]):
            if z["op"] != "zext" or z["id"] not in by:
                continue
            src = z["args"][0]
            sw = by[src]["width"]
            if sw >= z["width"]:
                continue
            remaining = 0
            for uid in uses.get(z["id"], ()):
                o = by[uid]
                args = o.get("args")
                if args:
                    for i, a in enumerate(args):
                        if a == z["id"] and _safe(o, i, sw):
                            args[i] = src
                remaining += _remaining(o, z["id"])
            if remaining:
                continue
            if z["id"] in keep or z.get("dst") in tops:
                continue
            dead.append(z["id"])
        if dead:
            deadset = set(dead)
            d["ops"] = [o for o in d["ops"] if o["id"] not in deadset]
            alive = {o["id"] for o in d["ops"]}
            d["drivers"] = [e for e in d.get("drivers", ())
                            if e["op"] in alive]
            stats["ext"] += len(dead)
        if not dead:
            break
    return dict(stats)
