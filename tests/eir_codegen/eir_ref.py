#!/usr/bin/env python3
"""Independent EIR reference interpreter for codegen fixtures.

Evaluates every node and sink in id/array order on each settle (the v1
semantics), with the normative three-phase step.  This is deliberately not the
grouped model: it is the oracle the generated C++ must match.
"""


def mask(value, width):
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def sext(value, width):
    if width <= 0:
        return 0
    if value & (1 << (width - 1)):
        return value - (1 << width)
    return value


def _sdiv(a, b, w):
    if b == 0:
        return 0
    sa = sext(a, w)
    sb = sext(b, w)
    q = abs(sa) // abs(sb)
    if (sa < 0) != (sb < 0):
        q = -q
    return mask(q, w)


def _smod(a, b, w):
    if b == 0:
        return 0
    sa = sext(a, w)
    sb = sext(b, w)
    r = abs(sa) % abs(sb)
    if sa < 0:
        r = -r
    return mask(r, w)


def _sar(a, b, w):
    if b >= w:
        return 0 if (a & (1 << (w - 1))) == 0 else ((1 << w) - 1)
    return mask(sext(a, w) >> b, w)


def _esc(ch):
    return {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}.get(ch, ch)


def format_value(fmt, args):
    out = []
    ai = 0
    i = 0
    while i < len(fmt):
        c = fmt[i]
        if c == "\\":
            i += 1
            if i < len(fmt):
                out.append(_esc(fmt[i]))
            i += 1
            continue
        if c != "%":
            out.append(c)
            i += 1
            continue
        i += 1
        if i >= len(fmt):
            out.append("%")
            break
        spec = fmt[i]
        i += 1
        if spec == "%":
            out.append("%")
            continue
        val, w, sgn = args[ai] if ai < len(args) else (0, 0, False)
        ai += 1
        if spec == "c":
            out.append(chr(val & 0xFF))
        elif spec in ("d", "D"):
            out.append(str(sext(val, w) if sgn else val))
        elif spec in ("x", "h"):
            out.append(format(val, "x"))
        elif spec in ("X", "H"):
            out.append(format(val, "X"))
        elif spec in ("b", "B"):
            out.append(format(val & ((1 << w) - 1), "0%db" % w) if w > 0
                       else "0")
        elif spec in ("o", "O"):
            out.append(format(val, "o"))
        else:
            out.append("<%" + spec + ">")
    return "".join(out)


class EirRef:
    def __init__(self, obj):
        self.obj = obj
        self.vars = {v["id"]: v for v in obj["vars"]}
        self.nodes = {n["id"]: n for n in obj["nodes"]}
        self.node_order = [n["id"] for n in obj["nodes"]]
        self.sinks = [dict(s) for s in obj.get("sinks", [])]
        self.outputs = list(obj.get("outputs", []))
        self.regs = {}
        for v in obj["vars"]:
            if v["kind"] == "reg":
                self.regs[v["id"]] = mask(int(v.get("init", "0")), v["width"])
        self.inputs = {v["id"]: 0 for v in obj["vars"] if v["kind"] == "input"}
        self.mems = {}
        for v in obj["vars"]:
            if v["kind"] == "mem":
                depth = v.get("array", {}).get("depth", 0) if v.get(
                    "array") else 0
                self.mems[v["id"]] = [0] * depth
        self.vals = {}
        self.next_regs = {}
        self.pending_writes = {}
        self.side_active = {}
        self.side_text = {}
        self.finished = False
        self.cycle = 0
        self.node_by_var = {}
        for n in obj["nodes"]:
            if n.get("var") is not None:
                self.node_by_var[n["var"]] = n["id"]
        self.reg_node_of_var = {}
        for n in obj["nodes"]:
            if n["kind"] == "reg":
                self.reg_node_of_var[n["var"]] = n["id"]

    def set_input(self, vid, value):
        self.inputs[vid] = mask(value, self.vars[vid]["width"])

    def read_output(self, vid):
        v = self.vars[vid]
        if v["kind"] == "input":
            return self.inputs[vid]
        if v["kind"] == "reg":
            return self.regs[vid]
        nid = self.node_by_var.get(vid)
        if nid is None:
            return 0
        return self.vals.get(nid, 0)

    def _eval(self, t):
        if "node" in t:
            nid = t["node"]
            n = self.nodes[nid]
            if n["kind"] == "input":
                return self.inputs[n["var"]]
            if n["kind"] == "reg":
                return self.regs[n["var"]]
            return self.vals.get(nid, 0)
        if "const" in t:
            return mask(int(str(t["const"]), 10), t["width"])
        name = t["op"]
        w = t["width"]
        sgn = bool(t.get("signed", False))
        args = [self._eval(a) for a in t.get("args", [])]
        if name == "not":
            return mask(~args[0], w)
        if name == "neg":
            return mask(-args[0], w)
        if name == "and":
            return mask(args[0] & args[1], w)
        if name == "or":
            return mask(args[0] | args[1], w)
        if name == "xor":
            return mask(args[0] ^ args[1], w)
        if name == "add":
            return mask(args[0] + args[1], w)
        if name == "sub":
            return mask(args[0] - args[1], w)
        if name == "mul":
            return mask(args[0] * args[1], w)
        if name == "div":
            return _sdiv(args[0], args[1], w) if sgn else (
                0 if args[1] == 0 else mask(args[0] // args[1], w))
        if name == "mod":
            return _smod(args[0], args[1], w) if sgn else (
                0 if args[1] == 0 else mask(args[0] % args[1], w))
        if name == "shl":
            aw = self._width(t["args"][0])
            return 0 if args[1] >= aw else mask(args[0] << args[1], w)
        if name == "shr":
            aw = self._width(t["args"][0])
            return 0 if args[1] >= aw else mask(args[0] >> args[1], w)
        if name == "sar":
            aw = self._width(t["args"][0])
            return mask(_sar(args[0], args[1], aw), w)
        if name == "eq":
            return 1 if args[0] == args[1] else 0
        if name == "ne":
            return 1 if args[0] != args[1] else 0
        if name in ("lt", "le", "gt", "ge"):
            x = sext(args[0], self._width(t["args"][0])) if sgn else args[0]
            y = sext(args[1], self._width(t["args"][1])) if sgn else args[1]
            return 1 if {"lt": x < y, "le": x <= y, "gt": x > y,
                         "ge": x >= y}[name] else 0
        if name == "logand":
            return 1 if (args[0] != 0 and args[1] != 0) else 0
        if name == "logor":
            return 1 if (args[0] != 0 or args[1] != 0) else 0
        if name == "lognot":
            return 1 if args[0] == 0 else 0
        if name == "redand":
            aw = self._width(t["args"][0])
            return 1 if args[0] == ((1 << aw) - 1) else 0
        if name == "redor":
            return 1 if args[0] != 0 else 0
        if name == "redxor":
            return bin(args[0]).count("1") & 1
        if name == "mux":
            return mask(args[1] if args[0] != 0 else args[2], w)
        if name == "concat":
            res = 0
            for a, at in zip(args, t["args"]):
                res = (res << self._width(at)) | a
            return mask(res, w)
        if name == "slice":
            return mask(args[0] >> int(t.get("lsb", 0)), w)
        if name == "sext":
            return mask(sext(args[0], self._width(t["args"][0])), w)
        if name == "zext":
            return mask(args[0], w)
        if name == "replicate":
            res = 0
            aw = self._width(t["args"][0])
            for _ in range(int(t.get("count", 1))):
                res = (res << aw) | args[0]
            return mask(res, w)
        raise ValueError("unknown op %r" % name)

    def _width(self, t):
        if "node" in t:
            return self.nodes[t["node"]]["width"]
        return t["width"]

    def _signed(self, t):
        if "node" in t:
            return bool(self.nodes[t["node"]].get("signed", False))
        return bool(t.get("signed", False))

    def settle(self):
        for nid in self.node_order:
            n = self.nodes[nid]
            kind = n["kind"]
            if kind == "input":
                continue
            if kind == "reg":
                self.next_regs[n["var"]] = mask(self._eval(n["expr"]),
                                                n["width"])
                continue
            if kind == "comb":
                self.vals[nid] = mask(self._eval(n["expr"]), n["width"])
                continue
            if kind == "mem_read":
                addr = self._eval(n["expr"])
                mem = self.mems[n["mem"]]
                val = mem[addr] if 0 <= addr < len(mem) else 0
                self.vals[nid] = mask(val, n["width"])
        for si, s in enumerate(self.sinks):
            kind = s["kind"]
            if kind == "mem_write":
                en = self._eval(s["enable"])
                if en:
                    self.pending_writes[si] = (self._eval(s["addr"]),
                                               self._eval(s["data"]))
                else:
                    self.pending_writes[si] = None
            elif kind in ("fwrite", "display"):
                en = True
                if kind == "fwrite" and s.get("enable") is not None:
                    en = self._eval(s["enable"]) != 0
                self.side_active[si] = en
                if en:
                    vals = []
                    for a in s.get("args", []):
                        vals.append((self._eval(a), self._width(a),
                                     self._signed(a)))
                    self.side_text[si] = format_value(s.get("format", ""), vals)
            elif kind == "finish":
                self.finished = True

    def commit(self):
        self.emitted = []
        self.emit_stdout = []
        self.emit_stderr = []
        reg_order = sorted(
            (nid for nid in self.node_order if self.nodes[nid]["kind"] ==
             "reg"), key=lambda x: x)
        for nid in reg_order:
            var = self.nodes[nid]["var"]
            val = self.next_regs.get(var, 0)
            if val != self.regs.get(var, 0):
                self.regs[var] = mask(val, self.vars[var]["width"])
        for si, s in enumerate(self.sinks):
            if s["kind"] != "mem_write":
                continue
            pending = self.pending_writes.get(si)
            if pending is None:
                continue
            addr, data = pending
            mem = self.mems[s["mem"]]
            if 0 <= addr < len(mem):
                mem[addr] = mask(data, self.vars[s["mem"]]["width"])
        for si, s in enumerate(self.sinks):
            if s["kind"] not in ("fwrite", "display"):
                continue
            if not self.side_active.get(si, False):
                continue
            text = self.side_text.get(si, "")
            if s["kind"] == "display":
                self.emit_stdout.append(text + "\n")
            elif int(s.get("fd", 1)) == 2:
                self.emit_stderr.append(text)
            else:
                self.emit_stdout.append(text)
            self.emitted.append(text)

    def step(self):
        self.settle()
        self.commit()
        self.settle()
        self.cycle += 1


def run_trace_streams(obj, rows, compare):
    """Return per-cycle trace lines plus exact stdout/stderr streams."""
    m = EirRef(obj)
    by_name = {v["name"]: v["id"] for v in obj["vars"]}
    width_of = {v["name"]: v["width"] for v in obj["vars"]}
    lines = []
    out_stdout = []
    out_stderr = []
    for cycle, row in enumerate(rows):
        for name, value in row.items():
            m.set_input(by_name[name], value)
        m.step()
        out_stdout.extend(m.emit_stdout)
        out_stderr.extend(m.emit_stderr)
        parts = [str(cycle)]
        for name in compare:
            value = m.read_output(by_name[name])
            lanes = max(1, (width_of[name] + 63) // 64)
            parts.append("%s=0x%0*x" % (name, lanes * 16, value))
        lines.append(" ".join(parts))
        out_stdout.append(" ".join(parts) + "\n")
    return lines, "".join(out_stdout), "".join(out_stderr), m


def run_trace(obj, rows, compare):
    """Backward-compatible combined text view (stdout then stderr)."""
    lines, out, err, m = run_trace_streams(obj, rows, compare)
    return lines, out + err, m
