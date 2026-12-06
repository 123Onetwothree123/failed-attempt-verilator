"""Alias removal: exact bit-copy ops are replaced by their source."""

import collections

from . import rewrite
from . import util
from .pipeline import register


@register
def alias(d):
    stats = collections.Counter()
    tops = rewrite.top_vars(d)
    keep_ops = rewrite.driver_ops(d)
    by_id = util.op_map(d)
    redirect = {}
    for o in d["ops"]:
        if o["id"] in redirect:
            continue
        name = o["op"]
        if name not in ("zext", "sext", "slice", "concat", "replicate"):
            continue
        args = o.get("args", ())
        if not args:
            continue
        src = by_id[rewrite.find(redirect, args[0])]
        if name in ("zext", "sext"):
            copy = src["width"] == o["width"]
        elif name == "slice":
            copy = o.get("lsb", 0) == 0 and src["width"] == o["width"]
        elif name == "concat":
            copy = len(args) == 1 and src["width"] == o["width"]
        else:
            copy = o.get("count") == 1 and src["width"] == o["width"]
        if not copy:
            continue
        if rewrite.elide(d, o, src["id"], tops, keep_ops, redirect):
            stats["aliased"] += 1
    rewrite.apply_redirects(d, redirect)
    return dict(stats)
