"""Common subexpression elimination over pure ops."""

import collections

from . import rewrite
from . import util
from .pipeline import register


@register
def cse(d):
    stats = collections.Counter()
    tops = rewrite.top_vars(d)
    keep_ops = rewrite.driver_ops(d)
    redirect = {}
    sigs = {}
    for o in d["ops"]:
        if o["id"] in redirect:
            continue
        if not util.is_pure(o):
            continue
        sig = (o["op"], o["width"], bool(o.get("signed")),
               tuple(rewrite.find(redirect, a) for a in o.get("args", ())),
               o.get("lsb"), o.get("count"))
        rep = sigs.get(sig)
        if rep is None:
            sigs[sig] = o
            continue
        if o["id"] in keep_ops:
            continue
        if o.get("dst") is not None and o["dst"] in tops:
            continue
        if rep.get("dst") is None and o.get("dst") is not None:
            rep["dst"] = o["dst"]
            o["dst"] = None
        redirect[o["id"]] = rep["id"]
        stats["merged"] += 1
    rewrite.apply_redirects(d, redirect)
    return dict(stats)
