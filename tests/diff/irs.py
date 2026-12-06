#!/usr/bin/env python3
"""Reference interpreter for the frozen gsim-sv-ir v1 contract."""

import json
from typing import Any


def bitmask(width: int) -> int:
    return (1 << width) - 1


def signed_value(value: int, width: int) -> int:
    value &= bitmask(width)
    if width > 0 and (value & (1 << (width - 1))):
        return value - (1 << width)
    return value


def trunc_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("IR division by zero")
    quotient = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        quotient = -quotient
    return quotient


def trunc_mod(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("IR division by zero")
    return a - trunc_div(a, b) * b


class Model:
    """Executable form of one gsim-sv-ir v1 design."""

    def __init__(self, document: dict[str, Any]):
        if document.get("format") != "gsim-sv-ir" or document.get("version") != 1:
            raise ValueError("not a gsim-sv-ir v1 document")
        self.document = document
        self.vars: list[dict[str, Any]] = document["vars"]
        self.ops: list[dict[str, Any]] = document["ops"]
        self.by_name = {v["name"]: v for v in self.vars}
        self.outputs: list[int] = document.get("outputs", [])
        self.drivers = {d["var"]: d["op"] for d in document.get("drivers", [])}
        self.values = [0] * len(self.ops)
        self.inputs: dict[int, int] = {}
        self.regs: dict[int, int] = {}
        self.mems: dict[int, dict[int, int]] = {}
        self.io_bytes = bytearray()
        self.finished = False
        self.cycle = 0
        for var in self.vars:
            vid = var["id"]
            width = var["width"]
            if var["kind"] == "reg":
                self.regs[vid] = int(var.get("init", "0")) & bitmask(width)
            elif var["kind"] == "input":
                self.inputs[vid] = 0
            elif var["kind"] == "mem":
                self.mems[vid] = {}
        self._validate()

    def _validate(self) -> None:
        for op in self.ops:
            if op["op"] == "unsupported":
                raise ValueError(
                    f"unsupported op at {op.get('loc', '?')}: {op.get('reason', '')}"
                )
            for arg in op.get("args", []):
                if not isinstance(arg, int) or arg >= op["id"]:
                    raise ValueError(f"op {op['id']} has non-topological arg {arg}")

    def set_input(self, name: str, value: int) -> None:
        var = self.by_name[name]
        if var["kind"] != "input":
            raise ValueError(f"{name} is not an input")
        self.inputs[var["id"]] = value & bitmask(var["width"])

    def _read_var(self, vid: int) -> int:
        var = self.vars[vid]
        if var["kind"] == "reg":
            return self.regs[vid]
        if var["kind"] == "input":
            return self.inputs[vid]
        raise ValueError(f"var op reads non-input/reg {var['name']}")

    def _op_width(self, oid: int) -> int:
        return self.ops[oid]["width"]

    def _binary(self, op: dict[str, Any], name: str) -> int:
        args = op["args"]
        a = self.values[args[0]]
        b = self.values[args[1]]
        width = op["width"]
        mask = bitmask(width)
        signed = op.get("signed", False)
        if name == "and":
            return (a & b) & mask
        if name == "or":
            return (a | b) & mask
        if name == "xor":
            return (a ^ b) & mask
        if name == "add":
            return (a + b) & mask
        if name == "sub":
            return (a - b) & mask
        if name == "mul":
            return (a * b) & mask
        if name == "div":
            if signed:
                a = signed_value(a, self._op_width(args[0]))
                b = signed_value(b, self._op_width(args[1]))
            return trunc_div(a, b) & mask
        if name == "mod":
            if signed:
                a = signed_value(a, self._op_width(args[0]))
                b = signed_value(b, self._op_width(args[1]))
            return trunc_mod(a, b) & mask
        if name == "shl":
            return (a << b) & mask
        if name == "shr":
            return (a >> b) & mask
        if name == "sar":
            return (signed_value(a, self._op_width(args[0])) >> b) & mask
        if name == "eq":
            return 1 if a == b else 0
        if name == "ne":
            return 1 if a != b else 0
        if name in ("lt", "le", "gt", "ge"):
            if signed:
                a = signed_value(a, self._op_width(args[0]))
                b = signed_value(b, self._op_width(args[1]))
            if name == "lt":
                return 1 if a < b else 0
            if name == "le":
                return 1 if a <= b else 0
            if name == "gt":
                return 1 if a > b else 0
            return 1 if a >= b else 0
        if name == "logand":
            return 1 if (a != 0 and b != 0) else 0
        if name == "logor":
            return 1 if (a != 0 or b != 0) else 0
        raise ValueError(f"unknown binary op {name}")

    def _evaluate(self, op: dict[str, Any]) -> int:
        name = op["op"]
        width = op["width"]
        mask = bitmask(width)
        args = op.get("args", [])
        if name == "const":
            return int(op["value"]) & mask
        if name == "var":
            return self._read_var(op["var"]) & mask
        if name == "mem_read":
            mem = self.mems[op["mem"]]
            addr = self.values[args[0]]
            depth = self.vars[op["mem"]]["array"]["depth"]
            if addr >= depth:
                return 0
            return mem.get(addr, 0) & mask
        if name in ("and", "or", "xor", "add", "sub", "mul", "div", "mod",
                    "shl", "shr", "sar", "eq", "ne", "lt", "le", "gt", "ge",
                    "logand", "logor"):
            return self._binary(op, name)
        if name == "not":
            return (~self.values[args[0]]) & mask
        if name == "neg":
            return (-self.values[args[0]]) & mask
        if name == "lognot":
            return 0 if self.values[args[0]] != 0 else 1
        if name in ("redand", "redor", "redxor"):
            value = self.values[args[0]]
            arg_width = self._op_width(args[0])
            if name == "redand":
                return 1 if value == bitmask(arg_width) else 0
            if name == "redor":
                return 1 if value != 0 else 0
            return bin(value & bitmask(arg_width)).count("1") & 1
        if name == "mux":
            cond, then_value, else_value = (self.values[a] for a in args)
            return (then_value if cond != 0 else else_value) & mask
        if name == "concat":
            value = 0
            for arg in args:
                arg_width = self._op_width(arg)
                value = (value << arg_width) | (self.values[arg] & bitmask(arg_width))
            return value & mask
        if name == "slice":
            return (self.values[args[0]] >> op["lsb"]) & mask
        if name == "sext":
            arg_width = self._op_width(args[0])
            return signed_value(self.values[args[0]], arg_width) & mask
        if name == "zext":
            return self.values[args[0]] & mask
        if name == "replicate":
            arg_width = self._op_width(args[0])
            piece = self.values[args[0]] & bitmask(arg_width)
            value = 0
            for _ in range(op["count"]):
                value = (value << arg_width) | piece
            return value & mask
        if name == "reg_next":
            return self.values[args[0]] & mask
        if name in ("mem_write", "fwrite", "display", "finish"):
            return 0
        raise ValueError(f"unknown op {name}")

    def _settle(self, record: bool, effects: bool) -> tuple[
            list[tuple[int, int]], list[tuple[int, int, int]]]:
        pending_regs: list[tuple[int, int]] = []
        pending_writes: list[tuple[int, int, int]] = []
        for op in self.ops:
            name = op["op"]
            value = self._evaluate(op)
            self.values[op["id"]] = value
            if record and name == "reg_next":
                pending_regs.append((op["reg"], value))
            elif record and name == "mem_write":
                addr, data, enable = (self.values[a] for a in op["args"])
                if enable != 0:
                    pending_writes.append((op["mem"], addr, data))
            elif effects and name == "finish":
                self.finished = True
            elif effects and name in ("fwrite", "display"):
                self._emit_formatted(op)
        return pending_regs, pending_writes

    def step(self) -> None:
        pending_regs, pending_writes = self._settle(True, True)
        for reg, value in pending_regs:
            var = self.vars[reg]
            self.regs[reg] = value & bitmask(var["width"])
        for mem, addr, data in pending_writes:
            depth = self.vars[mem]["array"]["depth"]
            if addr < depth:
                self.mems[mem][addr] = data & bitmask(self.vars[mem]["width"])
        self._settle(False, False)
        self.cycle += 1

    def _emit_formatted(self, op: dict[str, Any]) -> None:
        fmt = op.get("format", "")
        args = [self.values[a] for a in op.get("fmt_args", [])]
        out = bytearray()
        arg_index = 0
        index = 0
        while index < len(fmt):
            if fmt[index] == "%" and index + 1 < len(fmt):
                code = fmt[index + 1]
                value = args[arg_index] if arg_index < len(args) else 0
                arg_index += 1
                if code == "c":
                    out.append(value & 0xFF)
                elif code == "d":
                    out.extend(str(value).encode())
                elif code == "x":
                    out.extend(format(value, "x").encode())
                elif code == "%":
                    out.append(ord("%"))
                index += 2
            else:
                out.append(ord(fmt[index]))
                index += 1
        if op["op"] == "fwrite":
            self.io_bytes.extend(out)
        else:
            self.io_bytes.extend(out)

    def read_output(self, name: str) -> int:
        var = self.by_name[name]
        vid = var["id"]
        if var["kind"] == "reg":
            return self.regs[vid]
        if var["kind"] == "input":
            return self.inputs[vid]
        if var["kind"] == "mem":
            raise ValueError(f"{name} is a memory, not a scalar output")
        oid = self.drivers.get(vid)
        if oid is None:
            raise ValueError(f"output {name} has no driver")
        return self.values[oid] & bitmask(var["width"])

    def input_widths(self) -> dict[str, int]:
        return {
            v["name"]: v["width"]
            for v in self.vars
            if v["kind"] == "input" and v["name"] != "clock"
        }

    def output_names(self) -> list[str]:
        return [
            v["name"]
            for v in self.vars
            if v.get("top") and v.get("direction") == "output"
        ]


def load(path: str) -> Model:
    with open(path, "r", encoding="utf-8") as handle:
        return Model(json.load(handle))


def build_trace(case: dict[str, Any], model: Model) -> list[dict[str, int]]:
    widths = model.input_widths()
    defaults = {name: int(case.get("defaults", {}).get(name, 0)) for name in widths}
    rows: list[dict[str, int]] = []
    reset_cycles = int(case.get("reset_cycles", 20))
    for _ in range(reset_cycles):
        row = dict(defaults)
        row["reset"] = 1
        rows.append(row)
    for vector in case["vectors"]:
        row = dict(defaults)
        row.update({k: int(v) for k, v in vector.items()})
        row.setdefault("reset", 0)
        rows.append(row)
    for row in rows:
        for name, width in widths.items():
            if name not in row:
                raise ValueError(f"trace row missing input {name}")
            row[name] &= bitmask(width)
    return rows


def run_trace(model: Model, rows: list[dict[str, int]],
              compare: list[str]) -> list[str]:
    names = sorted(compare)
    lines: list[str] = []
    for cycle, row in enumerate(rows):
        for name, value in row.items():
            model.set_input(name, value)
        model.step()
        fields = [f"{name}={model.read_output(name)}" for name in names]
        lines.append(f"{cycle} " + " ".join(fields))
    return lines


def format_line(cycle: int, values: dict[str, int]) -> str:
    fields = [f"{name}={values[name]}" for name in sorted(values)]
    return f"{cycle} " + " ".join(fields)
