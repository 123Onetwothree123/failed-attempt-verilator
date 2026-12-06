"""Reference interpreter for the IR semantics in docs/IR.md section 5.

Widths are handled with arbitrary-precision Python integers; this module is the
oracle for the generated C++ model on M1 fixtures.

step() is three phases per the normative spec:
  1. pre-edge settle  -- evaluate every op, fill next-state / write / side-effect
                         buffers from the (pre-edge) state;
  2. commit           -- apply registers, then memories, then emit side effects;
  3. post-edge settle -- evaluate every op again so top outputs reflect the
                         post-edge register / memory state.
"""

from . import ir as ir_mod


class UnsupportedError(Exception):
    pass


def _sext(v, w):
    if w <= 0:
        return 0
    if v & (1 << (w - 1)):
        return v - (1 << w)
    return v


def _sdiv(a, b, w):
    if b == 0:
        return 0
    sa = _sext(a, w)
    sb = _sext(b, w)
    q = abs(sa) // abs(sb)
    if (sa < 0) != (sb < 0):
        q = -q
    return ir_mod.mask_py(q, w)


def _smod(a, b, w):
    if b == 0:
        return 0
    sa = _sext(a, w)
    sb = _sext(b, w)
    r = abs(sa) % abs(sb)
    if sa < 0:
        r = -r
    return ir_mod.mask_py(r, w)


def _sar(a, b, w):
    if b >= w:
        return 0 if (a & (1 << (w - 1))) == 0 else ((1 << w) - 1)
    return ir_mod.mask_py(_sext(a, w) >> b, w)


_ESC = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}


def format_value(fmt, args):
    """Render a Verilog-style format string against arg values.

    args is a list of (value, width, signed). Supports %%c, %%d, %%x, %%X,
    %%b, %%o, %%h, %%H, %%. Backslash escapes are interpreted Verilog-style.
    """
    out = []
    ai = 0
    i = 0
    n = len(fmt)
    while i < n:
        c = fmt[i]
        if c == "\\":
            i += 1
            if i < n:
                e = fmt[i]
                out.append(_ESC.get(e, e))
            i += 1
            continue
        if c == "%":
            i += 1
            if i >= n:
                out.append("%")
                break
            spec = fmt[i]
            i += 1
            if spec == "%":
                out.append("%")
                continue
            if ai < len(args):
                val, w, sgn = args[ai]
            else:
                val, w, sgn = 0, 0, False
            ai += 1
            if spec == "c":
                out.append(chr(val & 0xFF))
            elif spec in ("d", "D"):
                if sgn:
                    out.append(str(_sext(val, w)))
                else:
                    out.append(str(val))
            elif spec in ("x", "h"):
                out.append(format(val, "x"))
            elif spec in ("X", "H"):
                out.append(format(val, "X"))
            elif spec in ("b", "B"):
                if w <= 0:
                    out.append("0")
                else:
                    out.append(format(val & ((1 << w) - 1), "0%db" % w))
            elif spec in ("o", "O"):
                out.append(format(val, "o"))
            else:
                out.append("<%" + spec + ">")
            continue
        out.append(c)
        i += 1
    return "".join(out)


class Interp:
    def __init__(self, ir):
        self.ir = ir
        self.regs = {}
        self.mems = {}
        self.inputs = {}
        self.vals = {}
        self.finished = False
        self.output_lines = []
        self.cycle = 0

        for o in ir.ops:
            if o.op == "unsupported":
                raise UnsupportedError(o.reason or "unsupported op %d" % o.id)

        self.reg_next_ops = []       # sorted (op id, reg var id)
        self.mem_write_ops = []      # sorted op ids
        self.side_effect_ops = []    # sorted op ids

        for v in ir.vars:
            if v.kind == "reg":
                self.regs[v.id] = ir_mod.mask_py(int(v.init or 0), v.width)
            elif v.kind == "input":
                self.inputs[v.id] = 0
            elif v.kind == "mem":
                depth = v.array.get("depth", 0) if v.array else 0
                self.mems[v.id] = [0] * depth

        for o in ir.ops:
            if o.op == "reg_next":
                self.reg_next_ops.append((o.id, o.reg))
            elif o.op == "mem_write":
                self.mem_write_ops.append(o.id)
            elif o.op in ("fwrite", "display"):
                self.side_effect_ops.append(o.id)

        self._reg_next_val = {}
        self._mem_write_pending = {}
        self._side_text = {}
        self._side_active = {}

    def set_input(self, vid, value):
        self.inputs[vid] = ir_mod.mask_py(value, self.ir.var(vid).width)

    def get_input(self, vid):
        return self.inputs[vid]

    def read_output(self, vid):
        v = self.ir.var(vid)
        if v.kind == "reg":
            return self.regs[vid]
        if v.kind == "input":
            return self.inputs[vid]
        if v.kind in ("output", "wire"):
            drv = self.ir.drivers.get(vid)
            if drv is None:
                return 0
            return self.vals.get(drv, 0)
        return 0

    def _read_arg(self, oid):
        op = self.ir.op(oid)
        if op.is_const:
            return ir_mod.mask_py(int(op.value or 0), op.width)
        return self.vals[oid]

    def step(self):
        self._settle()
        self._commit()
        self._settle()
        self.cycle += 1

    def _settle(self):
        for op in self.ir.ops:
            name = op.op
            if name == "const":
                continue
            if name == "var":
                v = self.ir.var(op.var)
                if v.kind == "reg":
                    self.vals[op.id] = self.regs[v.id]
                else:
                    self.vals[op.id] = self.inputs[v.id]
            elif name == "reg_next":
                val = ir_mod.mask_py(self._read_arg(op.args[0]), op.width)
                self._reg_next_val[op.reg] = val
            elif name == "mem_read":
                addr = self._read_arg(op.args[0])
                mem = self.mems[op.mem]
                val = mem[addr] if addr < len(mem) else 0
                self.vals[op.id] = ir_mod.mask_py(val, op.width)
            elif name == "mem_write":
                addr = self._read_arg(op.args[0])
                data = self._read_arg(op.args[1])
                en = self._read_arg(op.args[2])
                if en:
                    self._mem_write_pending[op.id] = (addr, data)
                else:
                    self._mem_write_pending[op.id] = None
            elif name in ("fwrite", "display"):
                if name == "fwrite" and op.enable is not None:
                    active = bool(self._read_arg(op.enable))
                else:
                    active = True
                self._side_active[op.id] = active
                if active:
                    args = []
                    for oid in op.fmt_args:
                        aop = self.ir.op(oid)
                        args.append((self._read_arg(oid), aop.width, aop.signed))
                    self._side_text[op.id] = format_value(op.format or "", args)
            elif name == "finish":
                self.finished = True
            elif name == "unsupported":
                raise UnsupportedError(op.reason or "unsupported op %d" % op.id)
            else:
                self.vals[op.id] = self._eval_pure(op)

    def _commit(self):
        import sys
        for _opid, reg in self.reg_next_ops:
            val = self._reg_next_val.get(reg, 0)
            if val != self.regs.get(reg, 0):
                self.regs[reg] = ir_mod.mask_py(val, self.ir.var(reg).width)
        for opid in self.mem_write_ops:
            pending = self._mem_write_pending.get(opid)
            if pending is None:
                continue
            addr, data = pending
            op = self.ir.op(opid)
            arr = self.mems[op.mem]
            if addr < len(arr):
                arr[addr] = ir_mod.mask_py(data, self.ir.var(op.mem).width)
        for opid in self.side_effect_ops:
            if not self._side_active.get(opid, False):
                continue
            text = self._side_text.get(opid, "")
            op = self.ir.op(opid)
            if op.op == "fwrite":
                if op.fd == 2:
                    sys.stderr.write(text)
                    sys.stderr.flush()
                else:
                    sys.stdout.write(text)
                    sys.stdout.flush()
            else:
                sys.stdout.write(text)
                sys.stdout.write("\n")
                sys.stdout.flush()
            self.output_lines.append(text)

    def _eval_pure(self, op):
        ir = self.ir
        a = lambda i: self._read_arg(op.args[i])
        w = op.width
        m = ir_mod.mask_py
        name = op.op
        if name == "not":
            return m(~a(0), w)
        if name == "neg":
            return m(-a(0), w)
        if name == "and":
            return a(0) & a(1)
        if name == "or":
            return a(0) | a(1)
        if name == "xor":
            return a(0) ^ a(1)
        if name == "add":
            return m(a(0) + a(1), w)
        if name == "sub":
            return m(a(0) - a(1), w)
        if name == "mul":
            return m(a(0) * a(1), w)
        if name == "div":
            if op.signed:
                return _sdiv(a(0), a(1), w)
            return 0 if a(1) == 0 else m(a(0) // a(1), w)
        if name == "mod":
            if op.signed:
                return _smod(a(0), a(1), w)
            return 0 if a(1) == 0 else m(a(0) % a(1), w)
        if name == "shl":
            return 0 if a(1) >= ir.op(op.args[0]).width else m(a(0) << a(1), w)
        if name == "shr":
            return 0 if a(1) >= ir.op(op.args[0]).width else m(a(0) >> a(1), w)
        if name == "sar":
            return m(_sar(a(0), a(1), ir.op(op.args[0]).width), w)
        if name == "eq":
            return 1 if a(0) == a(1) else 0
        if name == "ne":
            return 1 if a(0) != a(1) else 0
        if name in ("lt", "le", "gt", "ge"):
            x = _sext(a(0), ir.op(op.args[0]).width) if op.signed else a(0)
            y = _sext(a(1), ir.op(op.args[1]).width) if op.signed else a(1)
            if name == "lt":
                return 1 if x < y else 0
            if name == "le":
                return 1 if x <= y else 0
            if name == "gt":
                return 1 if x > y else 0
            return 1 if x >= y else 0
        if name == "logand":
            return 1 if (a(0) != 0 and a(1) != 0) else 0
        if name == "logor":
            return 1 if (a(0) != 0 or a(1) != 0) else 0
        if name == "lognot":
            return 1 if a(0) == 0 else 0
        if name == "redand":
            return 1 if a(0) == ((1 << ir.op(op.args[0]).width) - 1) else 0
        if name == "redor":
            return 1 if a(0) != 0 else 0
        if name == "redxor":
            return bin(a(0)).count("1") & 1
        if name == "mux":
            return a(1) if (a(0) != 0) else a(2)
        if name == "concat":
            res = 0
            for i in range(len(op.args)):
                res = (res << ir.op(op.args[i]).width) | a(i)
            return m(res, w)
        if name == "slice":
            return m(a(0) >> op.lsb, w)
        if name == "sext":
            return m(_sext(a(0), ir.op(op.args[0]).width), w)
        if name == "zext":
            return m(a(0), w)
        if name == "replicate":
            res = 0
            aw = ir.op(op.args[0]).width
            for _ in range(op.count):
                res = (res << aw) | a(0)
            return m(res, w)
        raise UnsupportedError("unknown op %r" % name)
