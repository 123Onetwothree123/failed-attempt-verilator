"""Inline/extract cost model for the Stage 1 IR optimizer and codegen.

Public interface (stable; N3 imports it from codegen):

``materialize(op, uses, width_class, same_group=False) -> bool``
    Decide whether ``op`` must become a separate C++ value (a materialized
    node) instead of being inlined into its consumers.

    - ``op``: an IR op dict (or any object with an ``op``/``width`` attribute).
    - ``uses``: fanout, either an int or an iterable of consumer op ids.
    - ``width_class``: 0 for <= 64 bits, 1 for 65..128, 2 for > 128 (the
      values returned by ``gen.opt.util.width_class``).  An int larger than 2
      is accepted as a raw bit width and classified.
    - ``same_group``: True when every consumer lives in the same supernode as
      ``op``.

    Policy, derived from ``materialize_cost = cost * uses`` versus
    ``extract_cost = cost + node_cost`` with ``node_cost = 3``:

    - no uses: never materialize;
    - one use: never materialize a cheap op; a very wide expensive op may
      still be materialized so its result is not recomputed;
    - several uses in one group: materialize only when
      ``effective_cost * (uses - 1) > 3``;
    - several uses across groups: materialize (inlining would duplicate the
      expression into every group).

``expr_cost(ir, oid) -> int``
    Approximate primitive-op count of the expression cone rooted at op
    ``oid``.  ``ir`` is either the raw v1 IR dict or a ``gen.ir.IR``.  The
    walk is memoized per call, so each op is visited once; a shared
    subexpression still costs once per occurrence, which matches what
    inlining would duplicate.
"""

CHEAP_OPS = frozenset((
    "const", "var", "slice", "zext", "sext", "not", "and", "or", "xor",
    "eq", "ne", "mux", "redor", "redand", "redxor", "logand", "logor",
    "lognot", "neg"))
EXPENSIVE_OPS = frozenset((
    "mul", "div", "mod", "concat", "replicate", "sar", "mem_read"))

_OP_COST = {
    "const": 0, "var": 1, "mem_read": 3,
    "slice": 1, "zext": 1, "sext": 1, "not": 1, "neg": 1,
    "and": 1, "or": 1, "xor": 1,
    "add": 2, "sub": 2, "shl": 2, "shr": 2, "sar": 2,
    "concat": 2, "replicate": 2,
    "mul": 4, "div": 4, "mod": 4,
    "eq": 1, "ne": 1, "lt": 1, "le": 1, "gt": 1, "ge": 1,
    "logand": 1, "logor": 1, "lognot": 1,
    "redand": 1, "redor": 1, "redxor": 1, "mux": 1,
    "reg_next": 1, "mem_write": 2,
    "fwrite": 1, "display": 1, "finish": 0, "unsupported": 0,
}

NODE_COST = 3


def _field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _class(width_class):
    if isinstance(width_class, int) and width_class > 2:
        return 0 if width_class <= 64 else (1 if width_class <= 128 else 2)
    return int(width_class)


def op_cost_hint(op):
    """Approximate cost of one op without looking at its operands."""
    name = _field(op, "op", "")
    wc = _class(_field(op, "width", 1) or 1)
    return _OP_COST.get(name, 1) + wc


def materialize(op, uses, width_class, same_group=False):
    """Return True when ``op`` should stay a separate materialized value."""
    if isinstance(uses, int):
        nuses = uses
    else:
        nuses = len(list(uses))
    wc = _class(width_class)
    name = _field(op, "op", "")
    if nuses <= 0:
        return False
    cost = _OP_COST.get(name, 1) + wc
    if nuses == 1:
        return wc >= 2 and (name in EXPENSIVE_OPS or cost >= 4)
    if not same_group:
        return True
    return cost * (nuses - 1) > NODE_COST


def _ops_of(ir):
    if isinstance(ir, dict):
        return ir.get("ops", ())
    return getattr(ir, "ops", ())


def expr_cost(ir, oid):
    """Approximate primitive count of the cone rooted at ``oid``."""
    by_id = {}
    for o in _ops_of(ir):
        oid_ = _field(o, "id")
        by_id[oid_] = o
    memo = {}

    def visit(oid_):
        if oid_ in memo:
            return memo[oid_]
        o = by_id.get(oid_)
        if o is None:
            memo[oid_] = 0
            return 0
        memo[oid_] = 0
        name = _field(o, "op", "")
        total = _OP_COST.get(name, 1)
        for key in ("args", "fmt_args"):
            for a in _field(o, key, ()) or ():
                total += visit(a)
        en = _field(o, "enable")
        if en is not None:
            total += visit(en)
        memo[oid_] = total
        return total

    return visit(oid)
