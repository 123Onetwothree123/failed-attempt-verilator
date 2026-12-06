"""Pass registry and pipeline runner for the Stage 1 IR optimizer.

A pass is ``fn(ir_dict) -> dict|None``.  It mutates the dict in place.  Passes
must not renumber ids; the pipeline calls ``util.rebuild`` once at the end.
Optional modules (``simplify``, ``cse``, ``dce``, ``alias``, ``patterns``,
``bits``) register themselves on import, so a workstream can add a file without
editing this one.
"""

import importlib

from . import util

_REGISTRY = {}
_DEFAULT = set()
_OPTIONAL = ("simplify", "cse", "dce", "alias", "patterns", "bits",
             "casefold", "extfold")


def register(fn=None, *, default=True):
    def deco(f):
        _REGISTRY[f.__name__] = f
        if default:
            _DEFAULT.add(f.__name__)
        return f
    if fn is None:
        return deco
    return deco(fn)


def names():
    _import_optional()
    return sorted(_REGISTRY)


def default_names():
    _import_optional()
    return sorted(_DEFAULT)


def get(name):
    _import_optional()
    if name not in _REGISTRY:
        raise KeyError("unknown pass %r (have %s)"
                       % (name, ", ".join(sorted(_REGISTRY))))
    return _REGISTRY[name]


def _import_optional():
    for mod in _OPTIONAL:
        try:
            importlib.import_module("." + mod, __package__)
        except ImportError:
            pass


def run(d, passes=None, rebuild=True):
    _import_optional()
    if passes is None:
        passes = default_names()
    stats = {}
    for name in passes:
        if name not in _REGISTRY:
            raise KeyError("unknown pass %r" % name)
        res = _REGISTRY[name](d)
        if res:
            stats[name] = res
    if rebuild:
        util.rebuild(d)
        util.validate(d)
    return stats


def run_to_fixpoint(d, passes, max_rounds=8):
    """Run the listed passes until the op count stops shrinking."""
    _import_optional()
    last = None
    for _ in range(max_rounds):
        run(d, passes, rebuild=True)
        n = len(d["ops"])
        if n == last:
            break
        last = n
    return last
