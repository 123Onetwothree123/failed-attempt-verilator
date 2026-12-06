"""C++ codegen for the GSIM-style SV backend (G2).

Emits model.h / model.cpp implementing the GsimModel ABI with 8-bit coarse
activity words and the three-phase step() (pre-edge settle, commit, post-edge
settle). Values up to 64 bits use uint64_t, up to 128 bits use unsigned
__int128, and wider values use a fixed-lane GsimWide. Ops that cannot be
supported make the constructor abort with a clear reason.
"""

import json
import os

from . import ir as ir_mod
from . import group as group_mod

_CXX_KEYWORDS = {
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor",
    "bool", "break", "case", "catch", "char", "char16_t", "char32_t", "class",
    "compl", "const", "constexpr", "const_cast", "continue", "decltype",
    "default", "delete", "do", "double", "dynamic_cast", "else", "enum",
    "explicit", "export", "extern", "false", "float", "for", "friend", "goto",
    "if", "inline", "int", "long", "mutable", "namespace", "new", "noexcept",
    "not", "not_eq", "nullptr", "operator", "or", "or_eq", "private",
    "protected", "public", "register", "reinterpret_cast", "return", "short",
    "signed", "sizeof", "static", "static_assert", "static_cast", "struct",
    "switch", "template", "this", "thread_local", "throw", "true", "try",
    "typedef", "typeid", "typename", "union", "unsigned", "using", "virtual",
    "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
}

_ACTIVE_WIDTH = 8
_U64 = "uint64_t"
_U128 = "gs_u128"
_WIDE = "GsimWide"
_TYPE = {0: _U64, 1: _U128, 2: _WIDE}
_ARR = {0: "v64", 1: "v128", 2: "vW"}
_TO = {0: "gs_to_u64", 1: "gs_to_u128", 2: "gs_to_w"}


def clsv(width):
    if width <= 64:
        return 0
    if width <= 128:
        return 1
    return 2


def sanitize(name, used):
    out = []
    for c in name:
        if c.isalnum() or c == "_":
            out.append(c)
        else:
            out.append("_")
    s = "".join(out)
    if not s:
        s = "v"
    if s[0].isdigit():
        s = "_" + s
    if s in _CXX_KEYWORDS:
        s = "v_" + s
    base = s
    i = 1
    while s in used:
        s = "%s_%d" % (base, i)
        i += 1
    used.add(s)
    return s


def cxx_string(s):
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32 or ord(ch) >= 127:
            out.append("\\%03o" % ord(ch))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _mask_lit(w):
    return (1 << w) - 1


def _wrap(expr, w):
    if w >= 64:
        return "(%s)" % expr
    return "((%s) & 0x%XULL)" % (expr, _mask_lit(w))


def _mask_expr(expr, cls, w):
    if cls == 0:
        return _wrap(expr, w)
    if cls == 1:
        return "gs_m128((%s), %d)" % (expr, w)
    return "gs_w_mask((%s), %d)" % (expr, w)


def _cvt(expr, frm, to):
    if frm == to:
        return expr
    return "%s(%s)" % (_TO[to], expr)


def _finish(expr, dcls, ccls, w):
    masked = _mask_expr(expr, dcls, w)
    return _cvt(masked, dcls, ccls)


class _Model:
    def __init__(self, ir, cap, profile):
        self.ir = ir
        self.cap = cap
        self.profile = profile
        self.unsupported_reasons = []

        widths = [64] + [v.width for v in ir.vars] + [o.width for o in ir.ops]
        self.max_width = max(widths) if widths else 64
        self.lanes = max(2, (self.max_width + 63) // 64)

        self._collect_unsupported()

        self.data_op_ids = [
            o.id for o in ir.ops if not o.is_const and o.op != "unsupported"]
        self.op_set = set(self.data_op_ids)
        self.op_cls = {o.id: clsv(o.width) for o in ir.ops}

        part = group_mod.partition(ir, cap=cap)
        self.groups = part.groups
        self.group_of = part.group_of
        self.stats = part.stats
        self.n_groups = len(self.groups)
        self.n_words = max(1, (self.n_groups + _ACTIVE_WIDTH - 1) // _ACTIVE_WIDTH)

        self._build_successors()
        self._build_fields()
        self._build_regs()
        self._build_mems()
        self._build_ports()
        self._build_side_effects()
        self._build_activation()

    def _collect_unsupported(self):
        for o in self.ir.ops:
            if o.op == "unsupported":
                self.unsupported_reasons.append(
                    "op %d unsupported: %s" % (o.id, o.reason or "no reason"))
            if o.op in ("mem_read", "mem_write") and o.args:
                if self.ir.op(o.args[0]).width > 64:
                    self.unsupported_reasons.append(
                        "op %d (%s) address width %d > 64"
                        % (o.id, o.op, self.ir.op(o.args[0]).width))
            for aid in o.fmt_args:
                if self.ir.op(aid).width > 64:
                    self.unsupported_reasons.append(
                        "op %d (%s) fmt arg width %d > 64"
                        % (o.id, o.op, self.ir.op(aid).width))

    def _build_successors(self):
        succ = {oid: [] for oid in self.data_op_ids}
        for o in self.ir.ops:
            if o.is_const or o.op == "unsupported":
                continue
            for aid in list(o.args) + list(o.fmt_args):
                if aid in self.op_set:
                    succ[aid].append(o.id)
        self.succ = succ

    def _build_fields(self):
        self.top_output_driver = set()
        for vid in self.ir.outputs:
            v = self.ir.var(vid)
            if v.kind == "output":
                drv = self.ir.drivers.get(vid)
                if drv is not None:
                    self.top_output_driver.add(drv)

        self.field = {}
        for oid in self.data_op_ids:
            ext = any(self.group_of[s] != self.group_of[oid] for s in self.succ[oid])
            self.field[oid] = ext or (oid in self.top_output_driver)

        self.field_idx = {}
        counts = {0: 0, 1: 0, 2: 0}
        for oid in self.data_op_ids:
            if self.field[oid]:
                c = self.op_cls[oid]
                self.field_idx[oid] = (c, counts[c])
                counts[c] += 1
        self.n_fields = counts

    def _build_regs(self):
        reg_ops = sorted((o.id, o.reg) for o in self.ir.ops if o.op == "reg_next")
        self.reg_ops = reg_ops
        counts = {0: 0, 1: 0, 2: 0}
        self.reg_slot = {}
        for _opid, reg in reg_ops:
            c = clsv(self.ir.var(reg).width)
            self.reg_slot[reg] = (c, counts[c])
            counts[c] += 1
        self.n_regs = counts

    def _build_mems(self):
        self.mem_vars = [v for v in self.ir.vars if v.kind == "mem"]
        self.mem_idx = {v.id: i for i, v in enumerate(self.mem_vars)}
        self.mem_cls = {v.id: clsv(v.width) for v in self.mem_vars}
        self.n_mems = len(self.mem_vars)
        self.mem_write_ops = sorted(o.id for o in self.ir.ops if o.op == "mem_write")
        self.mem_write_idx = {oid: i for i, oid in enumerate(self.mem_write_ops)}
        self.n_mem_writes = len(self.mem_write_ops)

    def _build_ports(self):
        self.top_inputs = []
        self.top_outputs_comb = []
        self.top_outputs_reg = []
        for vid in self.ir.outputs:
            v = self.ir.var(vid)
            if v.kind == "input":
                self.top_inputs.append(v)
            elif v.kind == "output":
                self.top_outputs_comb.append(v)
            elif v.kind == "reg":
                self.top_outputs_reg.append(v)

        used = set()
        self.input_cname = {}
        for v in self.top_inputs:
            self.input_cname[v.id] = sanitize(v.name, used)
        self.mem_cname = {}
        for v in self.mem_vars:
            self.mem_cname[v.id] = sanitize(v.name, used)
        self.port_cname = {}
        for v in self.top_inputs:
            self.port_cname[v.id] = self.input_cname[v.id]
        for v in self.top_outputs_comb:
            self.port_cname[v.id] = sanitize(v.name, used)
        for v in self.top_outputs_reg:
            self.port_cname[v.id] = sanitize(v.name, used)

        self.ports = []
        for vid in self.ir.outputs:
            v = self.ir.var(vid)
            if v.kind == "input":
                self.ports.append((v, "input"))
            elif v.kind == "output":
                self.ports.append((v, "output"))
            elif v.kind == "reg":
                self.ports.append((v, "reg"))

        self.input_cls = {v.id: clsv(v.width) for v in self.top_inputs}

    def _build_side_effects(self):
        self.side_effect_ops = sorted(
            o.id for o in self.ir.ops if o.op in ("fwrite", "display"))
        self.side_effect_idx = {oid: i for i, oid in enumerate(self.side_effect_ops)}
        self.n_side_effects = len(self.side_effect_ops)

    def _build_activation(self):
        self.input_reader_groups = {}
        self.reg_reader_groups = {}
        self.mem_reader_groups = {}
        for o in self.ir.ops:
            if o.op == "var":
                v = self.ir.var(o.var)
                gid = self.group_of[o.id]
                if v.kind == "input":
                    self.input_reader_groups.setdefault(v.id, set()).add(gid)
                elif v.kind == "reg":
                    self.reg_reader_groups.setdefault(v.id, set()).add(gid)
            elif o.op == "mem_read":
                self.mem_reader_groups.setdefault(o.mem, set()).add(self.group_of[o.id])

        self.ext_succ_groups = {}
        for oid in self.data_op_ids:
            if not self.field[oid]:
                continue
            gs = set()
            for s in self.succ[oid]:
                sg = self.group_of[s]
                if sg != self.group_of[oid]:
                    gs.add(sg)
            self.ext_succ_groups[oid] = sorted(gs)


def _lit(value, width, cls, lanes):
    v = ir_mod.mask_py(value, width)
    if cls == 0:
        if width == 64:
            return "((uint64_t)0x%016XULL)" % v
        return "((uint64_t)0x%XULL)" % v
    if cls == 1:
        return "(((gs_u128)0x%016XULL << 64) | (gs_u128)0x%016XULL)" % (
            (v >> 64) & _mask_lit(64), v & _mask_lit(64))
    words = []
    for i in range(lanes):
        words.append("0x%016XULL" % ((v >> (64 * i)) & _mask_lit(64)))
    return "GsimWide{{%s}}" % ", ".join(words)


def _const_literal(op, lanes):
    return _lit(int(op.value or 0), op.width, clsv(op.width), lanes)


_HELPERS = r"""
static inline bool operator==(const GsimWide& a, const GsimWide& b) {
  for (int i = 0; i < GSIM_LANES; ++i) if (a.l[i] != b.l[i]) return false;
  return true;
}
static inline bool operator!=(const GsimWide& a, const GsimWide& b) {
  return !(a == b);
}

static inline uint64_t gs_mask(uint64_t v, int w) {
  if (w >= 64) return v;
  if (w <= 0) return 0;
  return v & ((1ULL << w) - 1ULL);
}
static inline uint64_t gs_sext(uint64_t v, int w) {
  if (w >= 64) return v;
  if (w <= 0) return 0;
  int s = 64 - w;
  return (uint64_t)((int64_t)(v << s) >> s);
}
static inline uint64_t gs_sar(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  if (b >= 64) return gs_mask((uint64_t)(sa < 0 ? -1 : 0), w);
  return gs_mask((uint64_t)(sa >> (int)b), w);
}
static inline uint64_t gs_sdiv(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  int64_t sb = (int64_t)gs_sext(b, w);
  if (sb == 0) return 0;
  if (sa == INT64_MIN && sb == -1) return gs_mask((uint64_t)sa, w);
  return gs_mask((uint64_t)(sa / sb), w);
}
static inline uint64_t gs_smod(uint64_t a, uint64_t b, int w) {
  int64_t sa = (int64_t)gs_sext(a, w);
  int64_t sb = (int64_t)gs_sext(b, w);
  if (sb == 0) return 0;
  if (sa == INT64_MIN && sb == -1) return 0;
  return gs_mask((uint64_t)(sa %% sb), w);
}

static inline gs_u128 gs_m128(gs_u128 v, int w) {
  if (w >= 128) return v;
  if (w <= 0) return 0;
  return v & ((((gs_u128)1) << w) - 1);
}
static inline gs_u128 gs_sext128(gs_u128 v, int w) {
  if (w >= 128) return v;
  if (w <= 0) return 0;
  int s = 128 - w;
  return (gs_u128)(((gs_s128)(v << s)) >> s);
}
static inline gs_u128 gs_shl128(gs_u128 a, gs_u128 b, int w) {
  if (b >= 128) return 0;
  return gs_m128(a << (int)b, w);
}
static inline gs_u128 gs_shr128(gs_u128 a, gs_u128 b, int w) {
  if (b >= 128) return 0;
  return gs_m128(a >> (int)b, w);
}
static inline gs_u128 gs_sar128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  if (b >= 128) return gs_m128((gs_u128)(sa < 0 ? -1 : 0), w);
  return gs_m128((gs_u128)(sa >> (int)b), w);
}
static inline gs_u128 gs_udiv128(gs_u128 a, gs_u128 b, int w) {
  if (b == 0) return 0;
  return gs_m128(a / b, w);
}
static inline gs_u128 gs_umod128(gs_u128 a, gs_u128 b, int w) {
  if (b == 0) return 0;
  return gs_m128(a %% b, w);
}
static inline gs_u128 gs_sdiv128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  gs_s128 sb = (gs_s128)gs_sext128(b, w);
  if (sb == 0) return 0;
  if (sa == (gs_s128)(((gs_u128)1) << 127) && sb == -1)
    return gs_m128((gs_u128)sa, w);
  return gs_m128((gs_u128)(sa / sb), w);
}
static inline gs_u128 gs_smod128(gs_u128 a, gs_u128 b, int w) {
  gs_s128 sa = (gs_s128)gs_sext128(a, w);
  gs_s128 sb = (gs_s128)gs_sext128(b, w);
  if (sb == 0) return 0;
  if (sa == (gs_s128)(((gs_u128)1) << 127) && sb == -1) return 0;
  return gs_m128((gs_u128)(sa %% sb), w);
}
static inline gs_u128 gs_shl128_const(gs_u128 a, int n, int w) {
  if (n <= 0) return gs_m128(a, w);
  if (n >= 128) return 0;
  return gs_m128(a << n, w);
}
static inline gs_u128 gs_shr128_const(gs_u128 a, int n, int w) {
  if (n <= 0) return gs_m128(a, w);
  if (n >= 128) return 0;
  return gs_m128(a >> n, w);
}
static inline uint64_t gs_redand128(gs_u128 a, int w) {
  return gs_m128(a, w) == gs_m128(~(gs_u128)0, w) ? 1 : 0;
}
static inline uint64_t gs_redor128(gs_u128 a, int w) {
  return gs_m128(a, w) != 0 ? 1 : 0;
}
static inline uint64_t gs_redxor128(gs_u128 a, int w) {
  gs_u128 x = gs_m128(a, w);
  return (uint64_t)((__builtin_popcountll((uint64_t)x) +
                     __builtin_popcountll((uint64_t)(x >> 64))) & 1);
}

static inline GsimWide gs_w_zero() {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = 0;
  return r;
}
static inline GsimWide gs_w_ones() {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = ~0ULL;
  return r;
}
static inline GsimWide gs_w_from64(uint64_t x) {
  GsimWide r = gs_w_zero();
  r.l[0] = x;
  return r;
}
static inline GsimWide gs_w_from128(gs_u128 x) {
  GsimWide r = gs_w_zero();
  r.l[0] = (uint64_t)x;
  r.l[1] = (uint64_t)(x >> 64);
  return r;
}
static inline gs_u128 gs_w_to128(const GsimWide& x) {
  return (((gs_u128)x.l[1]) << 64) | (gs_u128)x.l[0];
}
static inline uint64_t gs_to_u64(uint64_t x) { return x; }
static inline uint64_t gs_to_u64(gs_u128 x) { return (uint64_t)x; }
static inline uint64_t gs_to_u64(const GsimWide& x) { return x.l[0]; }
static inline gs_u128 gs_to_u128(uint64_t x) { return (gs_u128)x; }
static inline gs_u128 gs_to_u128(gs_u128 x) { return x; }
static inline gs_u128 gs_to_u128(const GsimWide& x) { return gs_w_to128(x); }
static inline GsimWide gs_to_w(uint64_t x) { return gs_w_from64(x); }
static inline GsimWide gs_to_w(gs_u128 x) { return gs_w_from128(x); }
static inline GsimWide gs_to_w(const GsimWide& x) { return x; }

static inline GsimWide gs_w_mask(GsimWide x, int w) {
  if (w <= 0) return gs_w_zero();
  int full = w / 64;
  int rem = w %% 64;
  for (int i = 0; i < GSIM_LANES; ++i) {
    if (i < full) continue;
    if (i == full && rem > 0) x.l[i] &= ((1ULL << rem) - 1ULL);
    else x.l[i] = 0;
  }
  return x;
}
static inline bool gs_w_signbit(const GsimWide& x, int w) {
  if (w <= 0) return false;
  return ((x.l[(w - 1) / 64] >> ((w - 1) %% 64)) & 1ULL) != 0;
}
static inline GsimWide gs_w_sext(GsimWide x, int w) {
  x = gs_w_mask(x, w);
  if (w <= 0 || w >= GSIM_LANES * 64) return x;
  int li = (w - 1) / 64;
  int bi = (w - 1) %% 64;
  if ((x.l[li] >> bi) & 1ULL) {
    if (bi < 63) x.l[li] |= (~0ULL) << (bi + 1);
    for (int i = li + 1; i < GSIM_LANES; ++i) x.l[i] = ~0ULL;
  }
  return x;
}
static inline int gs_w_cmp_u(const GsimWide& a, const GsimWide& b) {
  for (int i = GSIM_LANES - 1; i >= 0; --i) {
    if (a.l[i] != b.l[i]) return a.l[i] < b.l[i] ? -1 : 1;
  }
  return 0;
}
static inline int gs_w_cmp_s(const GsimWide& a, const GsimWide& b,
                             int wa, int wb) {
  GsimWide sa = gs_w_sext(a, wa);
  GsimWide sb = gs_w_sext(b, wb);
  bool na = (sa.l[GSIM_LANES - 1] >> 63) & 1ULL;
  bool nb = (sb.l[GSIM_LANES - 1] >> 63) & 1ULL;
  if (na != nb) return na ? -1 : 1;
  return gs_w_cmp_u(sa, sb);
}
static inline bool gs_w_nonzero(const GsimWide& a) {
  for (int i = 0; i < GSIM_LANES; ++i) if (a.l[i]) return true;
  return false;
}
static inline GsimWide gs_w_add(const GsimWide& a, const GsimWide& b) {
  GsimWide r;
  uint64_t carry = 0;
  for (int i = 0; i < GSIM_LANES; ++i) {
    gs_u128 s = (gs_u128)a.l[i] + b.l[i] + carry;
    r.l[i] = (uint64_t)s;
    carry = (uint64_t)(s >> 64);
  }
  return r;
}
static inline GsimWide gs_w_sub(const GsimWide& a, const GsimWide& b) {
  GsimWide r;
  uint64_t borrow = 0;
  for (int i = 0; i < GSIM_LANES; ++i) {
    gs_u128 d = (gs_u128)a.l[i] - b.l[i] - borrow;
    r.l[i] = (uint64_t)d;
    borrow = (d >> 64) ? 1 : 0;
  }
  return r;
}
static inline GsimWide gs_w_and(const GsimWide& a, const GsimWide& b) {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = a.l[i] & b.l[i];
  return r;
}
static inline GsimWide gs_w_or(const GsimWide& a, const GsimWide& b) {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = a.l[i] | b.l[i];
  return r;
}
static inline GsimWide gs_w_xor(const GsimWide& a, const GsimWide& b) {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = a.l[i] ^ b.l[i];
  return r;
}
static inline GsimWide gs_w_not(const GsimWide& a) {
  GsimWide r;
  for (int i = 0; i < GSIM_LANES; ++i) r.l[i] = ~a.l[i];
  return r;
}
static inline GsimWide gs_w_neg(const GsimWide& a) {
  return gs_w_sub(gs_w_zero(), a);
}
static inline GsimWide gs_w_mul(const GsimWide& a, const GsimWide& b) {
  GsimWide r = gs_w_zero();
  for (int i = 0; i < GSIM_LANES; ++i) {
    uint64_t carry = 0;
    for (int j = 0; i + j < GSIM_LANES; ++j) {
      gs_u128 cur = (gs_u128)a.l[i] * b.l[j] + r.l[i + j] + carry;
      r.l[i + j] = (uint64_t)cur;
      carry = (uint64_t)(cur >> 64);
    }
  }
  return r;
}
static inline uint64_t gs_w_shift_count(const GsimWide& b) {
  for (int i = 1; i < GSIM_LANES; ++i) if (b.l[i]) return ~0ULL;
  return b.l[0];
}
static inline GsimWide gs_w_shl(const GsimWide& a, const GsimWide& b, int w) {
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)w) return gs_w_zero();
  int ws = (int)(n / 64);
  int bs = (int)(n %% 64);
  GsimWide r = gs_w_zero();
  for (int i = 0; i < GSIM_LANES; ++i) {
    int src = i - ws;
    uint64_t v = src >= 0 ? a.l[src] : 0;
    uint64_t lo = src >= 1 ? a.l[src - 1] : 0;
    r.l[i] = bs == 0 ? v : ((v << bs) | (lo >> (64 - bs)));
  }
  return gs_w_mask(r, w);
}
static inline GsimWide gs_w_shr(const GsimWide& a, const GsimWide& b, int w) {
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)w) return gs_w_zero();
  int ws = (int)(n / 64);
  int bs = (int)(n %% 64);
  GsimWide r = gs_w_zero();
  for (int i = 0; i < GSIM_LANES; ++i) {
    int src = i + ws;
    uint64_t v = src < GSIM_LANES ? a.l[src] : 0;
    uint64_t hi = src + 1 < GSIM_LANES ? a.l[src + 1] : 0;
    r.l[i] = bs == 0 ? v : ((v >> bs) | (hi << (64 - bs)));
  }
  return gs_w_mask(r, w);
}
static inline GsimWide gs_w_shl_const(const GsimWide& a, int n, int w) {
  if (n <= 0) return gs_w_mask(a, w);
  if (n >= w) return gs_w_zero();
  return gs_w_shl(a, gs_w_from64((uint64_t)n), w);
}
static inline GsimWide gs_w_shr_const(const GsimWide& a, int n, int w) {
  if (n <= 0) return gs_w_mask(a, w);
  if (n >= w) return gs_w_zero();
  return gs_w_shr(a, gs_w_from64((uint64_t)n), w);
}
static inline GsimWide gs_w_sar(const GsimWide& a, const GsimWide& b, int aw) {
  bool neg = gs_w_signbit(a, aw);
  uint64_t n = gs_w_shift_count(b);
  if (n >= (uint64_t)aw)
    return gs_w_mask(neg ? gs_w_ones() : gs_w_zero(), aw);
  GsimWide r = gs_w_shr(a, gs_w_from64(n), aw);
  if (neg) {
    int start = (int)(aw - n);
    for (int p = start; p < aw; ++p)
      r.l[p / 64] |= (1ULL << (p %% 64));
  }
  return gs_w_mask(r, aw);
}
static inline void gs_ws_shl1(uint64_t* r, int n) {
  uint64_t carry = 0;
  for (int i = 0; i < n; ++i) {
    uint64_t nc = r[i] >> 63;
    r[i] = (r[i] << 1) | carry;
    carry = nc;
  }
}
static inline int gs_ws_cmp(const uint64_t* a, const uint64_t* b, int n) {
  for (int i = n - 1; i >= 0; --i) {
    if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
  }
  return 0;
}
static inline void gs_ws_sub(uint64_t* a, const uint64_t* b, int n) {
  uint64_t borrow = 0;
  for (int i = 0; i < n; ++i) {
    gs_u128 d = (gs_u128)a[i] - b[i] - borrow;
    a[i] = (uint64_t)d;
    borrow = (d >> 64) ? 1 : 0;
  }
}
static inline void gs_w_udivmod(const GsimWide& a, const GsimWide& b, int w,
                                GsimWide* q, GsimWide* m) {
  uint64_t r[GSIM_LANES + 1];
  uint64_t bd[GSIM_LANES + 1];
  for (int i = 0; i < GSIM_LANES + 1; ++i) {
    r[i] = 0;
    bd[i] = i < GSIM_LANES ? b.l[i] : 0;
  }
  GsimWide qq = gs_w_zero();
  bool zero = true;
  for (int i = 0; i < GSIM_LANES; ++i) if (b.l[i]) zero = false;
  if (!zero) {
    for (int i = w - 1; i >= 0; --i) {
      gs_ws_shl1(r, GSIM_LANES + 1);
      if ((a.l[i / 64] >> (i %% 64)) & 1ULL) r[0] |= 1ULL;
      if (gs_ws_cmp(r, bd, GSIM_LANES + 1) >= 0) {
        gs_ws_sub(r, bd, GSIM_LANES + 1);
        qq.l[i / 64] |= 1ULL << (i %% 64);
      }
    }
  }
  if (q) *q = gs_w_mask(qq, w);
  if (m) {
    GsimWide rr;
    for (int i = 0; i < GSIM_LANES; ++i) rr.l[i] = r[i];
    *m = gs_w_mask(rr, w);
  }
}
static inline GsimWide gs_w_udiv(const GsimWide& a, const GsimWide& b, int w) {
  GsimWide q;
  gs_w_udivmod(a, b, w, &q, nullptr);
  return q;
}
static inline GsimWide gs_w_umod(const GsimWide& a, const GsimWide& b, int w) {
  GsimWide m;
  gs_w_udivmod(a, b, w, nullptr, &m);
  return m;
}
static inline GsimWide gs_w_negmask(const GsimWide& a, int w) {
  return gs_w_mask(gs_w_neg(gs_w_mask(a, w)), w);
}
static inline GsimWide gs_w_sdiv(const GsimWide& a, const GsimWide& b, int w) {
  bool na = gs_w_signbit(a, w);
  bool nb = gs_w_signbit(b, w);
  GsimWide ma = na ? gs_w_negmask(a, w) : gs_w_mask(a, w);
  GsimWide mb = nb ? gs_w_negmask(b, w) : gs_w_mask(b, w);
  GsimWide q = gs_w_udiv(ma, mb, w);
  if (na != nb) q = gs_w_negmask(q, w);
  return gs_w_mask(q, w);
}
static inline GsimWide gs_w_smod(const GsimWide& a, const GsimWide& b, int w) {
  bool na = gs_w_signbit(a, w);
  bool nb = gs_w_signbit(b, w);
  GsimWide ma = na ? gs_w_negmask(a, w) : gs_w_mask(a, w);
  GsimWide mb = nb ? gs_w_negmask(b, w) : gs_w_mask(b, w);
  GsimWide m = gs_w_umod(ma, mb, w);
  if (na) m = gs_w_negmask(m, w);
  return gs_w_mask(m, w);
}
static inline uint64_t gs_w_redand(const GsimWide& a, int w) {
  return gs_w_cmp_u(gs_w_mask(a, w), gs_w_mask(gs_w_ones(), w)) == 0 ? 1 : 0;
}
static inline uint64_t gs_w_redor(const GsimWide& a, int w) {
  return gs_w_nonzero(gs_w_mask(a, w)) ? 1 : 0;
}
static inline uint64_t gs_w_redxor(const GsimWide& a, int w) {
  GsimWide x = gs_w_mask(a, w);
  int p = 0;
  for (int i = 0; i < GSIM_LANES; ++i)
    p ^= __builtin_popcountll(x.l[i]) & 1;
  return (uint64_t)p;
}

static std::string gs_fmt(const char* fmt, const uint64_t* vals,
                          const int* widths, const bool* sgns, int n) {
  std::string out;
  int ai = 0;
  for (const char* p = fmt; *p; ++p) {
    char c = *p;
    if (c == '\\') {
      ++p;
      if (!*p) break;
      char e = *p;
      switch (e) {
        case 'n': out.push_back('\n'); break;
        case 't': out.push_back('\t'); break;
        case 'r': out.push_back('\r'); break;
        case '\\': out.push_back('\\'); break;
        case '"': out.push_back('"'); break;
        default: out.push_back(e); break;
      }
      continue;
    }
    if (c != '%') { out.push_back(c); continue; }
    ++p;
    if (!*p) { out.push_back('%'); break; }
    char spec = *p;
    if (spec == '%') { out.push_back('%'); continue; }
    uint64_t val = (ai < n) ? vals[ai] : 0;
    int w = (ai < n) ? widths[ai] : 0;
    bool sgn = (ai < n) ? sgns[ai] : false;
    ++ai;
    char tmp[80];
    switch (spec) {
      case 'c': out.push_back((char)(val & 0xFF)); break;
      case 'd': case 'D':
        if (sgn) { snprintf(tmp, sizeof(tmp), "%lld", (long long)gs_sext(val, w)); }
        else { snprintf(tmp, sizeof(tmp), "%llu", (unsigned long long)val); }
        out += tmp; break;
      case 'x': case 'h':
        snprintf(tmp, sizeof(tmp), "%llx", (unsigned long long)val); out += tmp; break;
      case 'X': case 'H':
        snprintf(tmp, sizeof(tmp), "%llX", (unsigned long long)val); out += tmp; break;
      case 'b': case 'B':
        for (int i = w - 1; i >= 0; --i)
          out.push_back(((val >> i) & 1ULL) ? '1' : '0');
        break;
      case 'o': case 'O':
        snprintf(tmp, sizeof(tmp), "%llo", (unsigned long long)val); out += tmp; break;
      default:
        out += "<%"; out.push_back(spec); out += '>';
        break;
    }
  }
  return out;
}
"""


def _helpers(lanes):
    return _HELPERS.replace("%%", "%")


def activate_groups(group_ids):
    by_word = {}
    for gid in group_ids:
        by_word[gid // _ACTIVE_WIDTH] = by_word.get(gid // _ACTIVE_WIDTH, 0)
        by_word[gid // _ACTIVE_WIDTH] |= (1 << (gid % _ACTIVE_WIDTH))
    out = []
    for w in sorted(by_word):
        out.append("active_[%d] |= 0x%02Xu;" % (w, by_word[w]))
    return out


def _port_type(v):
    if v.width <= 64:
        return "uint64_t"
    return "std::array<uint64_t, GSIM_LANES>"


def _generate_header(m):
    lines = []
    add = lines.append
    add("#pragma once")
    add("#include <cstdint>")
    add("#include <cstdio>")
    add("#include <cstring>")
    add("#include <cstdlib>")
    add("#include <string>")
    add("#include <vector>")
    add("#include <array>")
    add("")
    add("using gs_u128 = unsigned __int128;")
    add("using gs_s128 = __int128;")
    add("static constexpr int GSIM_LANES = %d;" % m.lanes)
    add("struct GsimWide { uint64_t l[GSIM_LANES]; };")
    add("")
    add("/// GSIM-style 2-state execution model. See docs/CODEGEN.md for the ABI.")
    add("class GsimModel {")
    add(" public:")
    add("  GsimModel();")
    add("  void step();")
    add("  uint64_t cycle() const;")
    add("  bool finished() const;")
    for v in m.top_inputs:
        c = m.port_cname[v.id]
        t = _port_type(v)
        if v.width <= 64:
            add("  void set_%s(%s v);" % (c, t))
        else:
            add("  void set_%s(const %s& v);" % (c, t))
        add("  %s get_%s() const;" % (t, c))
    for v in m.top_outputs_comb:
        c = m.port_cname[v.id]
        add("  %s get_%s() const;" % (_port_type(v), c))
    for v in m.top_outputs_reg:
        c = m.port_cname[v.id]
        add("  %s get_%s() const;" % (_port_type(v), c))
    if m.profile:
        add("  uint64_t profile_groups_checked() const;")
        add("  uint64_t profile_groups_active() const;")
        add("  uint64_t profile_ops_evaluated() const;")
    add("")
    add(" private:")
    add("  void settle();")
    add("  void commit();")
    for gid in range(m.n_groups):
        add("  inline void g%d(uint8_t& f);" % gid)
    add("")
    for c in (0, 1, 2):
        add("  std::array<%s, %d> %s;" % (_TYPE[c], m.n_fields[c], _ARR[c]))
    for c in (0, 1, 2):
        add("  std::array<%s, %d> reg%d_;" % (_TYPE[c], m.n_regs[c], c))
        add("  std::array<%s, %d> reg_next_buf%d_;" % (_TYPE[c], m.n_regs[c], c))
    add("  std::array<uint8_t, %d> active_;" % m.n_words)
    for v in m.top_inputs:
        add("  %s in_%s;" % (_TYPE[m.input_cls[v.id]], m.input_cname[v.id]))
    add("  std::array<uint64_t, %d> mem_write_en_;" % m.n_mem_writes)
    add("  std::array<uint64_t, %d> mem_write_addr_;" % m.n_mem_writes)
    for c in (0, 1, 2):
        add("  std::array<%s, %d> mem_write_data%d_;"
            % (_TYPE[c], m.n_mem_writes, c))
    add("  std::array<std::string, %d> side_buf_;" % m.n_side_effects)
    add("  std::array<uint8_t, %d> side_en_;" % m.n_side_effects)
    for v in m.mem_vars:
        add("  std::vector<%s> mem_%s;"
            % (_TYPE[m.mem_cls[v.id]], m.mem_cname[v.id]))
    add("  uint64_t cycle_;")
    add("  bool finished_;")
    if m.profile:
        add("  uint64_t profile_groups_checked_;")
        add("  uint64_t profile_groups_active_;")
        add("  uint64_t profile_ops_evaluated_;")
    add("};")
    add("")
    add("/// Number of top-level ports (inputs then outputs).")
    add("int gsim_port_count();")
    add("/// Name of port i.")
    add("const char* gsim_port_name(int i);")
    add("/// True when port i is a top-level input.")
    add("bool gsim_port_is_input(int i);")
    add("/// Number of 64-bit words in port i's value.")
    add("int gsim_port_lane_count(int i);")
    add("/// 64-bit word lane of port i; lanes are little-endian.")
    add("uint64_t gsim_port_get_lane(const GsimModel& m, int i, int lane);")
    add("/// Set top-level input port i from little-endian 64-bit lanes.")
    add("void gsim_port_set_lanes(GsimModel& m, int i, const uint64_t* lanes, "
        "int n);")
    add("/// Current low 64-bit word of port i.")
    add("uint64_t gsim_port_get(const GsimModel& m, int i);")
    add("/// Set the low 64-bit word of top-level input port i.")
    add("void gsim_port_set(GsimModel& m, int i, uint64_t v);")
    return "\n".join(lines) + "\n"


def _generate_source(m):
    ir = m.ir
    lines = []
    add = lines.append
    add('#include "model.h"')
    add("#include <cstdint>")
    add("#include <cstdio>")
    add("#include <cstring>")
    add("#include <cstdlib>")
    add("#include <string>")
    add("#include <vector>")
    add("#include <array>")
    add("")
    add(_helpers(m.lanes).rstrip("\n"))
    add("")

    def read(oid):
        o = ir.op(oid)
        if o.is_const:
            return _const_literal(o, m.lanes)
        if o.op == "unsupported":
            return _lit(0, o.width, m.op_cls[oid], m.lanes)
        if m.field[oid]:
            c, idx = m.field_idx[oid]
            return "%s[%d]" % (_ARR[c], idx)
        return "l%d" % oid

    def activate_in_group(gid, succ_groups):
        same = []
        later = {}
        gw = gid // _ACTIVE_WIDTH
        for sg in succ_groups:
            sw = sg // _ACTIVE_WIDTH
            if sw == gw:
                same.append(sg)
            else:
                later.setdefault(sw, []).append(sg)
        out = []
        if same:
            mask = 0
            for sg in same:
                mask |= (1 << (sg % _ACTIVE_WIDTH))
            out.append("f |= 0x%02Xu;" % mask)
        for sw in sorted(later):
            mask = 0
            for sg in later[sw]:
                mask |= (1 << (sg % _ACTIVE_WIDTH))
            out.append("active_[%d] |= 0x%02Xu;" % (sw, mask))
        return out

    def emit_field_op(oid, expr):
        c, fi = m.field_idx[oid]
        arr = _ARR[c]
        add("  { %s _n = %s; if (_n != %s[%d]) { %s[%d] = _n;"
            % (_TYPE[c], expr, arr, fi, arr, fi))
        for s in activate_in_group(m.group_of[oid], m.ext_succ_groups[oid]):
            add("    %s" % s)
        add("  } }")

    def emit_local_op(oid, expr):
        add("  l%d = %s;" % (oid, expr))

    def compute_expr(o):
        w = o.width
        name = o.op
        ccls = clsv(w)
        argw = [ir.op(x).width for x in o.args]
        argc = [clsv(x) for x in argw]
        dcls = max([ccls] + argc) if argc else ccls

        def arg(index):
            return _cvt(read(o.args[index]), argc[index], dcls)

        def finish(expr):
            return _finish(expr, dcls, ccls, w)

        def bool_expr(cond):
            return "((%s) ? 1ULL : 0ULL)" % cond

        if name == "not":
            if dcls == 0:
                return _wrap("~(%s)" % arg(0), w)
            if dcls == 1:
                return finish("~(%s)" % arg(0))
            return finish("gs_w_not(%s)" % arg(0))
        if name == "neg":
            if dcls == 0:
                return _wrap("(0ULL - (%s))" % arg(0), w)
            if dcls == 1:
                return finish("((gs_u128)0 - (%s))" % arg(0))
            return finish("gs_w_neg(%s)" % arg(0))
        if name in ("and", "or", "xor", "add", "sub", "mul"):
            if dcls == 0:
                opstr = {"and": "&", "or": "|", "xor": "^",
                         "add": "+", "sub": "-", "mul": "*"}[name]
                return _wrap("((%s) %s (%s))" % (arg(0), opstr, arg(1)), w)
            if dcls == 1:
                opstr = {"and": "&", "or": "|", "xor": "^",
                         "add": "+", "sub": "-", "mul": "*"}[name]
                return finish("((%s) %s (%s))" % (arg(0), opstr, arg(1)))
            fn = "gs_w_%s" % name
            return finish("%s(%s, %s)" % (fn, arg(0), arg(1)))
        if name in ("div", "mod"):
            if dcls == 0:
                if o.signed:
                    fn = "gs_sdiv" if name == "div" else "gs_smod"
                    return "%s((%s), (%s), %d)" % (fn, arg(0), arg(1), w)
                opstr = "/" if name == "div" else "%"
                return _wrap("(((%s) == 0) ? 0ULL : ((%s) %s (%s)))"
                             % (arg(1), arg(0), opstr, arg(1)), w)
            if dcls == 1:
                if o.signed:
                    fn = "gs_sdiv128" if name == "div" else "gs_smod128"
                else:
                    fn = "gs_udiv128" if name == "div" else "gs_umod128"
                return finish("%s((%s), (%s), %d)" % (fn, arg(0), arg(1), w))
            if o.signed:
                fn = "gs_w_sdiv" if name == "div" else "gs_w_smod"
            else:
                fn = "gs_w_udiv" if name == "div" else "gs_w_umod"
            return finish("%s((%s), (%s), %d)" % (fn, arg(0), arg(1), w))
        if name in ("shl", "shr"):
            if dcls == 0:
                opstr = "<<" if name == "shl" else ">>"
                return _wrap("(((%s) >= 64) ? 0ULL : ((%s) %s (%s)))"
                             % (arg(1), arg(0), opstr, arg(1)), w)
            if dcls == 1:
                fn = "gs_shl128" if name == "shl" else "gs_shr128"
                return finish("%s((%s), (%s), 128)" % (fn, arg(0), arg(1)))
            fn = "gs_w_shl" if name == "shl" else "gs_w_shr"
            return finish("%s((%s), (%s), GSIM_LANES * 64)"
                          % (fn, arg(0), arg(1)))
        if name == "sar":
            aw = argw[0]
            if dcls == 0:
                return _wrap("gs_sar((%s), (%s), %d)" % (arg(0), arg(1), aw), w)
            if dcls == 1:
                return finish("gs_sar128((%s), (%s), %d)" % (arg(0), arg(1), aw))
            return finish("gs_w_sar((%s), (%s), %d)" % (arg(0), arg(1), aw))
        if name in ("eq", "ne"):
            if dcls == 2:
                cmp = "gs_w_cmp_u(%s, %s)" % (arg(0), arg(1))
                return bool_expr(cmp + (" == 0" if name == "eq" else " != 0"))
            opstr = "==" if name == "eq" else "!="
            return bool_expr("(%s) %s (%s)" % (arg(0), opstr, arg(1)))
        if name in ("lt", "le", "gt", "ge"):
            opstr = {"lt": "<", "le": "<=", "gt": ">", "ge": ">="}[name]
            if dcls == 2:
                cmp = "gs_w_cmp_s(%s, %s, %d, %d)" % (
                    arg(0), arg(1), argw[0], argw[1])
                return bool_expr(cmp + " " + opstr + " 0")
            if o.signed:
                if dcls == 0:
                    x = "gs_sext((%s), %d)" % (arg(0), argw[0])
                    y = "gs_sext((%s), %d)" % (arg(1), argw[1])
                    return bool_expr("(int64_t)(%s) %s (int64_t)(%s)"
                                     % (x, opstr, y))
                x = "gs_sext128((%s), %d)" % (arg(0), argw[0])
                y = "gs_sext128((%s), %d)" % (arg(1), argw[1])
                return bool_expr("(gs_s128)(%s) %s (gs_s128)(%s)"
                                 % (x, opstr, y))
            return bool_expr("(%s) %s (%s)" % (arg(0), opstr, arg(1)))
        if name in ("logand", "logor"):
            if dcls == 2:
                nz = ["gs_w_nonzero(%s)" % arg(i) for i in (0, 1)]
            else:
                nz = ["(%s) != 0" % arg(i) for i in (0, 1)]
            joiner = " && " if name == "logand" else " || "
            return bool_expr(" && ".join(nz) if name == "logand"
                             else " || ".join(nz))
        if name == "lognot":
            if dcls == 2:
                return bool_expr("!gs_w_nonzero(%s)" % arg(0))
            return bool_expr("(%s) == 0" % arg(0))
        if name in ("redand", "redor", "redxor"):
            aw = argw[0]
            ac = argc[0]
            x = read(o.args[0])
            if ac == 2:
                return "%s(%s, %d)" % ("gs_w_" + name, x, aw)
            if ac == 1:
                return "%s(%s, %d)" % ("gs_" + name + "128", x, aw)
            if name == "redand":
                return bool_expr("(%s) == 0x%XULL" % (x, _mask_lit(aw)))
            if name == "redor":
                return bool_expr("(%s) != 0" % x)
            return "((__builtin_popcountll(%s) & 1ULL))" % x
        if name == "mux":
            cc = argc[0]
            dcls = max([ccls, argc[1], argc[2]])
            cond = read(o.args[0])
            then = _cvt(read(o.args[1]), argc[1], dcls)
            els = _cvt(read(o.args[2]), argc[2], dcls)
            return _finish("(((%s) != 0) ? (%s) : (%s))" % (cond, then, els),
                           dcls, ccls, w)
        if name == "concat":
            refs = [read(x) for x in o.args]
            widths = [ir.op(x).width for x in o.args]
            total = sum(widths)
            offset = total
            terms = []
            for ref, aw, ac in zip(refs, widths, argc):
                offset -= aw
                val = _cvt(ref, ac, ccls)
                if ccls == 0:
                    terms.append("(%s)" % val if offset == 0
                                 else "((%s) << %d)" % (val, offset))
                elif ccls == 1:
                    terms.append("gs_shl128_const(%s, %d, %d)"
                                 % (val, offset, total))
                else:
                    terms.append("gs_w_shl_const(%s, %d, %d)"
                                 % (val, offset, total))
            if len(terms) == 1:
                expr = terms[0]
            elif ccls == 2:
                expr = terms[0]
                for term in terms[1:]:
                    expr = "gs_w_or(%s, %s)" % (expr, term)
            else:
                expr = " | ".join(terms)
            return _finish(expr, ccls, ccls, w)
        if name == "slice":
            ac = argc[0]
            x = read(o.args[0])
            lsb = op_int(o, "lsb")
            if ac == 0:
                expr = "(0ULL)" if lsb >= 64 else "((%s) >> %d)" % (x, lsb)
            elif ac == 1:
                expr = "gs_shr128_const(%s, %d, %d)" % (x, lsb, argw[0])
            else:
                expr = "gs_w_shr_const(%s, %d, %d)" % (x, lsb, argw[0])
            masked = _mask_expr(expr, ac, w)
            return _cvt(masked, ac, ccls)
        if name == "sext":
            aw = argw[0]
            x = _cvt(read(o.args[0]), argc[0], ccls)
            if ccls == 0:
                return _wrap("gs_sext((%s), %d)" % (x, aw), w)
            if ccls == 1:
                return _mask_expr("gs_sext128((%s), %d)" % (x, aw), 1, w)
            return _mask_expr("gs_w_sext((%s), %d)" % (x, aw), 2, w)
        if name == "zext":
            return _mask_expr(_cvt(read(o.args[0]), argc[0], ccls), ccls, w)
        if name == "replicate":
            aw = argw[0]
            x = read(o.args[0])
            ac = argc[0]
            val = _cvt(x, ac, ccls)
            total = aw * op_int(o, "count")
            terms = []
            for k in range(op_int(o, "count")):
                offset = (op_int(o, "count") - 1 - k) * aw
                if ccls == 0:
                    terms.append("(%s)" % val if offset == 0
                                 else "((%s) << %d)" % (val, offset))
                elif ccls == 1:
                    terms.append("gs_shl128_const(%s, %d, %d)"
                                 % (val, offset, total))
                else:
                    terms.append("gs_w_shl_const(%s, %d, %d)"
                                 % (val, offset, total))
            expr = terms[0] if len(terms) == 1 else " | ".join(terms)
            if ccls == 2 and len(terms) > 1:
                expr = terms[0]
                for term in terms[1:]:
                    expr = "gs_w_or(%s, %s)" % (expr, term)
            return _finish(expr, ccls, ccls, w)
        raise ValueError("unknown op %r" % name)

    def op_int(o, field):
        value = getattr(o, field)
        return int(value) if value is not None else 0

    for gid, members in enumerate(m.groups):
        add("inline void GsimModel::g%d(uint8_t& f) {" % gid)
        add("  (void)f;")
        local_ops = []
        for oid in members:
            o = ir.op(oid)
            if o.op in ("reg_next", "mem_write", "fwrite", "display", "finish"):
                continue
            if not m.field[oid]:
                local_ops.append(oid)
        for oid in local_ops:
            add("  %s l%d;" % (_TYPE[m.op_cls[oid]], oid))
        for oid in members:
            o = ir.op(oid)
            name = o.op
            if name == "var":
                v = ir.var(o.var)
                vc = clsv(v.width)
                if v.kind == "reg":
                    c, idx = m.reg_slot[o.var]
                    val = "reg%d_[%d]" % (c, idx)
                else:
                    vc = m.input_cls[o.var]
                    val = "in_%s" % m.input_cname[o.var]
                expr = _finish(val, vc, m.op_cls[oid], o.width)
                if m.field[oid]:
                    emit_field_op(oid, expr)
                else:
                    emit_local_op(oid, expr)
            elif name == "reg_next":
                rv = ir.var(o.reg)
                rc = clsv(rv.width)
                c, idx = m.reg_slot[o.reg]
                arg = read(o.args[0])
                ac = m.op_cls[o.args[0]]
                expr = _cvt(_mask_expr(arg, ac, rv.width), ac, rc)
                add("  reg_next_buf%d_[%d] = %s;" % (c, idx, expr))
            elif name == "mem_read":
                mv = ir.var(o.mem)
                mc = m.mem_cls[o.mem]
                depth = mv.array.get("depth", 0) if mv.array else 0
                addr = read(o.args[0])
                add("  { uint64_t _a%d = gs_to_u64(%s);" % (oid, addr))
                zero = {0: "0ULL", 1: "(gs_u128)0", 2: "gs_w_zero()"}[mc]
                val = "((_a%d < %d) ? mem_%s[_a%d] : %s)" % (
                    oid, depth, m.mem_cname[o.mem], oid, zero)
                expr = _cvt(_mask_expr(val, mc, o.width), mc, m.op_cls[oid])
                if m.field[oid]:
                    emit_field_op(oid, expr)
                else:
                    emit_local_op(oid, expr)
                add("  }")
            elif name == "mem_write":
                wi = m.mem_write_idx[oid]
                mv = ir.var(o.mem)
                mc = m.mem_cls[o.mem]
                en = read(o.args[2])
                addr = read(o.args[0])
                data = read(o.args[1])
                dc = m.op_cls[o.args[1]]
                add("  if (%s) {" % _cvt(en, m.op_cls[o.args[2]], 0))
                add("    mem_write_en_[%d] = 1;" % wi)
                add("    mem_write_addr_[%d] = gs_to_u64(%s);" % (wi, addr))
                add("    mem_write_data%d_[%d] = %s;"
                    % (mc, wi, _cvt(_mask_expr(data, dc, mv.width), dc, mc)))
                add("  } else {")
                add("    mem_write_en_[%d] = 0;" % wi)
                add("  }")
            elif name in ("fwrite", "display"):
                si = m.side_effect_idx[oid]
                k = len(o.fmt_args)
                if o.op == "fwrite" and o.enable is not None:
                    en = read(o.enable)
                    add("  side_en_[%d] = (%s) ? 1 : 0;"
                        % (si, _cvt(en, m.op_cls[o.enable], 0)))
                    add("  if (side_en_[%d]) {" % si)
                    indent = "    "
                else:
                    add("  side_en_[%d] = 1;" % si)
                    indent = "  "
                if k == 0:
                    add("%sside_buf_[%d] = gs_fmt(%s, nullptr, nullptr, "
                        "nullptr, 0);"
                        % (indent, si, cxx_string(o.format or "")))
                else:
                    vals = ", ".join(
                        "gs_to_u64(%s)" % read(x) for x in o.fmt_args)
                    ws = ", ".join(str(ir.op(x).width) for x in o.fmt_args)
                    ss = ", ".join("true" if ir.op(x).signed else "false"
                                   for x in o.fmt_args)
                    add("%s{ uint64_t _fv[%d] = {%s}; int _fw[%d] = {%s}; "
                        "bool _fs[%d] = {%s};"
                        % (indent, k, vals, k, ws, k, ss))
                    add("%s  side_buf_[%d] = gs_fmt(%s, _fv, _fw, _fs, %d); }"
                        % (indent, si, cxx_string(o.format or ""), k))
                if o.op == "fwrite" and o.enable is not None:
                    add("  }")
            elif name == "finish":
                add("  finished_ = true;")
            else:
                expr = compute_expr(o)
                if m.field[oid]:
                    emit_field_op(oid, expr)
                else:
                    emit_local_op(oid, expr)
        add("}")
        add("")

    add("void GsimModel::settle() {")
    for w in range(m.n_words):
        if w * _ACTIVE_WIDTH >= m.n_groups:
            break
        n_valid = min(_ACTIVE_WIDTH, m.n_groups - w * _ACTIVE_WIDTH)
        if m.profile:
            add("  if (active_[%d]) { profile_groups_checked_ += %d;" % (w, n_valid))
        else:
            add("  if (active_[%d]) {" % w)
        add("    uint8_t f = active_[%d];" % w)
        add("    active_[%d] = 0;" % w)
        for b in range(n_valid):
            gid = w * _ACTIVE_WIDTH + b
            if m.profile:
                add("    if (f & 0x%02Xu) { profile_groups_active_++; "
                    "profile_ops_evaluated_ += %d; g%d(f); }"
                    % (1 << b, len(m.groups[gid]), gid))
            else:
                add("    if (f & 0x%02Xu) g%d(f);" % (1 << b, gid))
        add("  }")
    add("}")
    add("")

    add("void GsimModel::commit() {")
    for _opid, reg in m.reg_ops:
        c, idx = m.reg_slot[reg]
        add("  { %s _nv = reg_next_buf%d_[%d]; if (_nv != reg%d_[%d]) { "
            "reg%d_[%d] = _nv;" % (_TYPE[c], c, idx, c, idx, c, idx))
        for s in activate_groups(m.reg_reader_groups.get(reg, [])):
            add("    %s" % s)
        add("  } }")
    for v in m.mem_vars:
        add("  bool _mw_%d = false;" % v.id)
    for wi, oid in enumerate(m.mem_write_ops):
        o = ir.op(oid)
        mv = ir.var(o.mem)
        mc = m.mem_cls[o.mem]
        depth = mv.array.get("depth", 0) if mv.array else 0
        add("  if (mem_write_en_[%d]) { uint64_t _a = mem_write_addr_[%d];"
            % (wi, wi))
        add("    if (_a < %d) mem_%s[_a] = gs_to_%s(mem_write_data%d_[%d]);"
            % (depth, m.mem_cname[o.mem], {0: "u64", 1: "u128", 2: "w"}[mc],
               mc, wi))
        add("    _mw_%d = true; }" % o.mem)
    for v in m.mem_vars:
        add("  if (_mw_%d) {" % v.id)
        for s in activate_groups(m.mem_reader_groups.get(v.id, [])):
            add("    %s" % s)
        add("  }")
    for si, oid in enumerate(m.side_effect_ops):
        o = ir.op(oid)
        add("  if (side_en_[%d]) {" % si)
        if o.op == "display":
            add("    fputs(side_buf_[%d].c_str(), stdout); fputc('\\n', "
                "stdout); fflush(stdout);" % si)
        else:
            add("    { FILE* _fp = (%d == 2) ? stderr : stdout; "
                "fputs(side_buf_[%d].c_str(), _fp); fflush(_fp); }"
                % (o.fd, si))
        add("  }")
    add("}")
    add("")

    add("void GsimModel::step() {")
    add("  settle();")
    add("  commit();")
    add("  settle();")
    add("  cycle_++;")
    add("}")
    add("")

    add("GsimModel::GsimModel() {")
    if m.unsupported_reasons:
        for reason in m.unsupported_reasons:
            add("  fprintf(stderr, \"%%s\\n\", %s);"
                % cxx_string("unsupported: " + reason))
        add("  std::abort();")
    add("  cycle_ = 0;")
    add("  finished_ = false;")
    for c in (0, 1, 2):
        add("  %s.fill(%s);" % (_ARR[c], {0: "0", 1: "0", 2: "GsimWide{}"}[c]))
    for c in (0, 1, 2):
        add("  reg%d_.fill(%s);" % (c, {0: "0", 1: "0", 2: "GsimWide{}"}[c]))
        add("  reg_next_buf%d_.fill(%s);"
            % (c, {0: "0", 1: "0", 2: "GsimWide{}"}[c]))
        add("  mem_write_data%d_.fill(%s);"
            % (c, {0: "0", 1: "0", 2: "GsimWide{}"}[c]))
    add("  active_.fill(0xFF);")
    add("  mem_write_en_.fill(0);")
    add("  mem_write_addr_.fill(0);")
    add("  side_en_.fill(0);")
    for v in m.top_inputs:
        add("  in_%s = %s;" % (m.input_cname[v.id],
                              {0: "0", 1: "0", 2: "GsimWide{}"}[
                                  m.input_cls[v.id]]))
    for _opid, reg in m.reg_ops:
        rv = ir.var(reg)
        c, idx = m.reg_slot[reg]
        add("  reg%d_[%d] = %s;"
            % (c, idx, _lit(int(rv.init or 0), rv.width, c, m.lanes)))
    for v in m.mem_vars:
        depth = v.array.get("depth", 0) if v.array else 0
        add("  mem_%s.assign(%d, %s);"
            % (m.mem_cname[v.id], depth,
               {0: "0", 1: "0", 2: "GsimWide{}"}[m.mem_cls[v.id]]))
    if m.profile:
        add("  profile_groups_checked_ = 0;")
        add("  profile_groups_active_ = 0;")
        add("  profile_ops_evaluated_ = 0;")
    add("}")
    add("")

    add("uint64_t GsimModel::cycle() const { return cycle_; }")
    add("bool GsimModel::finished() const { return finished_; }")
    add("")

    def emit_return_value(expr, cls):
        if cls == 0:
            add("  return %s;" % expr)
        elif cls == 1:
            add("  gs_u128 _x = %s;" % expr)
            add("  std::array<uint64_t, GSIM_LANES> r{};")
            add("  r[0] = (uint64_t)_x; r[1] = (uint64_t)(_x >> 64);")
            add("  return r;")
        else:
            add("  GsimWide _x = %s;" % expr)
            add("  std::array<uint64_t, GSIM_LANES> r{};")
            add("  for (int i = 0; i < GSIM_LANES; ++i) r[i] = _x.l[i];")
            add("  return r;")

    def emit_port_value(expr, vc):
        add("  std::array<uint64_t, GSIM_LANES> r{};")
        if vc == 1:
            add("  gs_u128 _x = %s;" % expr)
            add("  r[0] = (uint64_t)_x; r[1] = (uint64_t)(_x >> 64);")
        elif vc == 2:
            add("  GsimWide _x = %s;" % expr)
            add("  for (int i = 0; i < GSIM_LANES; ++i) r[i] = _x.l[i];")
        add("  return r;")

    for v in m.top_inputs:
        c = m.port_cname[v.id]
        ic = m.input_cname[v.id]
        vc = m.input_cls[v.id]
        if v.width <= 64:
            add("void GsimModel::set_%s(uint64_t val) {" % c)
            if v.width < 64:
                add("  val &= 0x%XULL;" % _mask_lit(v.width))
            add("  if (val != in_%s) {" % ic)
            add("    in_%s = val;" % ic)
            for s in activate_groups(m.input_reader_groups.get(v.id, [])):
                add("    %s" % s)
            add("  }")
            add("}")
            add("uint64_t GsimModel::get_%s() const { return in_%s; }"
                % (c, ic))
        else:
            add("void GsimModel::set_%s(const std::array<uint64_t, "
                "GSIM_LANES>& v) {" % c)
            if vc == 1:
                add("  gs_u128 val = (((gs_u128)v[1]) << 64) | v[0];")
            else:
                add("  GsimWide val = gs_w_zero();")
                add("  for (int i = 0; i < GSIM_LANES; ++i) val.l[i] = v[i];")
            add("  val = %s;" % _mask_expr("val", vc, v.width))
            add("  if (val != in_%s) {" % ic)
            add("    in_%s = val;" % ic)
            for s in activate_groups(m.input_reader_groups.get(v.id, [])):
                add("    %s" % s)
            add("  }")
            add("}")
            add("std::array<uint64_t, GSIM_LANES> GsimModel::get_%s() const {"
                % c)
            emit_port_value("in_%s" % ic, vc)
            add("}")
    for v in m.top_outputs_comb:
        c = m.port_cname[v.id]
        vc = clsv(v.width)
        add("%s GsimModel::get_%s() const {" % (_port_type(v), c))
        drvid = ir.drivers.get(v.id)
        if drvid is None:
            if v.width <= 64:
                add("  return 0;")
            else:
                add("  std::array<uint64_t, GSIM_LANES> r{};")
                add("  return r;")
        else:
            dcls = m.op_cls[drvid]
            expr = read(drvid)
            if v.width <= 64:
                add("  return %s;" % _cvt(expr, dcls, 0))
            else:
                emit_port_value(expr, dcls)
        add("}")
    for v in m.top_outputs_reg:
        c = m.port_cname[v.id]
        rc, idx = m.reg_slot[v.id]
        add("%s GsimModel::get_%s() const {" % (_port_type(v), c))
        expr = "reg%d_[%d]" % (rc, idx)
        if v.width <= 64:
            add("  return %s;" % expr)
        else:
            emit_port_value(expr, rc)
        add("}")
    if m.profile:
        add("uint64_t GsimModel::profile_groups_checked() const { return "
            "profile_groups_checked_; }")
        add("uint64_t GsimModel::profile_groups_active() const { return "
            "profile_groups_active_; }")
        add("uint64_t GsimModel::profile_ops_evaluated() const { return "
            "profile_ops_evaluated_; }")
    add("")
    add("int gsim_port_count() { return %d; }" % len(m.ports))
    add("const char* gsim_port_name(int i) {")
    add("  static const char* const names[%d] = {%s};"
        % (len(m.ports), ", ".join(cxx_string(v.name) for v, _k in m.ports)))
    add("  return (i >= 0 && i < %d) ? names[i] : \"\";" % len(m.ports))
    add("}")
    add("bool gsim_port_is_input(int i) {")
    add("  static const bool inputs[%d] = {%s};"
        % (len(m.ports), ", ".join("true" if k == "input" else "false"
                                   for _v, k in m.ports)))
    add("  return (i >= 0 && i < %d) ? inputs[i] : false;" % len(m.ports))
    add("}")
    add("int gsim_port_lane_count(int i) {")
    add("  static const int counts[%d] = {%s};"
        % (len(m.ports), ", ".join(str(max(1, (v.width + 63) // 64))
                                   for v, _k in m.ports)))
    add("  return (i >= 0 && i < %d) ? counts[i] : 0;" % len(m.ports))
    add("}")
    add("uint64_t gsim_port_get_lane(const GsimModel& m, int i, int lane) {")
    add("  (void)m; (void)lane;")
    add("  switch (i) {")
    for i, (v, k) in enumerate(m.ports):
        c = m.port_cname[v.id]
        if v.width <= 64:
            add("    case %d: return (lane == 0) ? m.get_%s() : 0;" % (i, c))
        else:
            add("    case %d: { auto a = m.get_%s(); "
                "return (lane >= 0 && lane < GSIM_LANES) ? a[lane] : 0; }"
                % (i, c))
    add("    default: return 0;")
    add("  }")
    add("}")
    add("void gsim_port_set_lanes(GsimModel& m, int i, const uint64_t* lanes, "
        "int n) {")
    add("  (void)m; (void)lanes; (void)n;")
    add("  switch (i) {")
    for i, (v, k) in enumerate(m.ports):
        if k != "input":
            add("    case %d: break;" % i)
            continue
        c = m.port_cname[v.id]
        if v.width <= 64:
            add("    case %d: m.set_%s(n > 0 ? lanes[0] : 0); break;" % (i, c))
        else:
            add("    case %d: { std::array<uint64_t, GSIM_LANES> a{}; "
                "for (int k = 0; k < n && k < GSIM_LANES; ++k) a[k] = lanes[k]; "
                "m.set_%s(a); break; }" % (i, c))
    add("    default: break;")
    add("  }")
    add("}")
    add("uint64_t gsim_port_get(const GsimModel& m, int i) {")
    add("  return gsim_port_get_lane(m, i, 0);")
    add("}")
    add("void gsim_port_set(GsimModel& m, int i, uint64_t v) {")
    add("  gsim_port_set_lanes(m, i, &v, 1);")
    add("}")

    return "\n".join(lines) + "\n"


def generate(ir, out_dir, cap=35, profile=False):
    m = _Model(ir, cap, profile)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "model.h"), "w") as f:
        f.write(_generate_header(m))
    with open(os.path.join(out_dir, "model.cpp"), "w") as f:
        f.write(_generate_source(m))
    with open(os.path.join(out_dir, "stats.json"), "w") as f:
        json.dump(m.stats, f, sort_keys=True, indent=2)
    return m


def main(argv):
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--ir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--max-supernode", type=int, default=35)
    p.add_argument("--profile", action="store_true")
    args = p.parse_args(argv)
    ir = ir_mod.load_ir(args.ir)
    m = generate(ir, args.out, cap=args.max_supernode, profile=args.profile)
    print(json.dumps(m.stats, sort_keys=True, indent=2))


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
