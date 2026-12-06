"""Shared IR model and helpers for the GSIM-style SV backend (G2)."""

import json

MAX_WIDTH_64 = 64


def load_ir(path):
    with open(path, "r") as f:
        obj = json.load(f)
    return IR(obj)


class Var:
    __slots__ = ("id", "name", "width", "signed", "kind", "top", "direction",
                 "init", "reset", "array")

    def __init__(self, d):
        self.id = d["id"]
        self.name = d["name"]
        self.width = d["width"]
        self.signed = bool(d.get("signed", False))
        self.kind = d["kind"]
        self.top = bool(d.get("top", False))
        self.direction = d.get("direction", "input")
        self.init = d.get("init", "0")
        self.reset = d.get("reset")
        self.array = d.get("array")


class Op:
    __slots__ = ("id", "op", "width", "signed", "args", "dst", "var", "reg",
                 "mem", "value", "lsb", "count", "fd", "format", "fmt_args",
                 "reason", "loc", "enable")

    def __init__(self, d):
        self.id = d["id"]
        self.op = d["op"]
        self.width = d["width"]
        self.signed = bool(d.get("signed", False))
        self.args = list(d.get("args", []))
        self.dst = d.get("dst")
        self.var = d.get("var")
        self.reg = d.get("reg")
        self.mem = d.get("mem")
        self.value = d.get("value")
        self.lsb = d.get("lsb")
        self.count = d.get("count")
        self.fd = d.get("fd")
        self.format = d.get("format")
        self.fmt_args = list(d.get("fmt_args", []))
        self.reason = d.get("reason")
        self.loc = d.get("loc")
        self.enable = d.get("enable")

    @property
    def is_const(self):
        return self.op == "const"

    @property
    def is_sink(self):
        return self.op in ("mem_write", "fwrite", "display", "finish",
                           "unsupported")

    @property
    def produces_value(self):
        return not (self.is_const or self.is_sink)

    def data_args(self):
        return self.args


class IR:
    def __init__(self, obj):
        self.format = obj.get("format", "gsim-sv-ir")
        self.version = obj.get("version", 1)
        self.design = obj.get("design", "top")
        self.clock = obj.get("clock", "clock")
        self.reset = obj.get("reset", "reset")
        self.reset_active_high = bool(obj.get("reset_active_high", True))
        self.vars = [Var(v) for v in obj.get("vars", [])]
        self.ops = [Op(o) for o in obj.get("ops", [])]
        self.drivers = {d["var"]: d["op"] for d in obj.get("drivers", [])}
        self.outputs = list(obj.get("outputs", []))
        self.stats = obj.get("stats", {})

        self.var_by_id = {v.id: v for v in self.vars}
        self.op_by_id = {o.id: o for o in self.ops}

    def var(self, vid):
        return self.var_by_id[vid]

    def op(self, oid):
        return self.op_by_id[oid]

    def arg_op(self, oid):
        o = self.op_by_id[oid]
        if o.is_const:
            return None
        return o


def mask(value, width):
    if width <= 0:
        return 0
    if width >= 64:
        return value & ((1 << 64) - 1)
    return value & ((1 << width) - 1)


def mask_py(value, width):
    """Arbitrary precision mask."""
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def sext_py(value, width):
    if width <= 0:
        return 0
    if value & (1 << (width - 1)):
        return value - (1 << width)
    return value


def op_width(ir, oid):
    return ir.op(oid).width


def op_signed(ir, oid):
    return ir.op(oid).signed
