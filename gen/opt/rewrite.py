"""Shared in-place rewrite helpers for the Stage 1 IR passes."""

from . import util


def top_vars(d):
    return {v["id"] for v in d["vars"] if v.get("top")}


def driver_ops(d):
    outs = set(d.get("outputs", ()))
    return {x["op"] for x in d.get("drivers", ()) if x["var"] in outs}


def find(redirect, oid):
    while oid in redirect:
        nxt = redirect[oid]
        if nxt == oid:
            break
        oid = nxt
    return oid


def apply_redirects(d, redirect):
    if not redirect:
        return
    for o in d["ops"]:
        args = o.get("args")
        if args:
            o["args"] = [find(redirect, a) for a in args]
        fa = o.get("fmt_args")
        if fa:
            o["fmt_args"] = [find(redirect, a) for a in fa]
        if o.get("enable") is not None:
            o["enable"] = find(redirect, o["enable"])


def set_const(o, value, width):
    o["op"] = "const"
    o["args"] = []
    o.pop("lsb", None)
    o.pop("count", None)
    o["signed"] = False
    o["width"] = width
    o["value"] = str(util.mask(value, width))
    o["dst"] = None


def elide(d, o, src_id, tops, keep_ops, redirect):
    """Make every user of o read src_id instead.

    Ops that drive a top-level var or an ``outputs`` port must keep their
    identity, so o is rewritten as a same-width zext copy of src instead.
    Otherwise users are redirected and o is left for DCE.  Returns True when
    o was redirected.
    """
    if (o.get("dst") is not None and o["dst"] in tops) or o["id"] in keep_ops:
        if o["op"] == "zext" and o.get("args") == [src_id] \
                and o.get("lsb") is None:
            return False
        o["op"] = "zext"
        o["args"] = [src_id]
        o["signed"] = False
        o.pop("lsb", None)
        o.pop("count", None)
        return False
    redirect[o["id"]] = find(redirect, src_id)
    return True
