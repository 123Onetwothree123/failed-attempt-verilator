#!/usr/bin/env python3
"""Generate the checked-in IR fixtures used by the differential harness."""

import json
import os
import sys


class Builder:
    """Small ordered IR builder; ids are assigned in creation order."""

    def __init__(self, design):
        self.design = design
        self.vars = []
        self.ops = []
        self.drivers = []
        self.outputs = []
        self.stats = {}

    def var(self, name, width, *, signed=False, kind="wire", top=False,
            direction=None, init="0", array=None, reset=None):
        vid = len(self.vars)
        entry = {
            "id": vid,
            "name": name,
            "width": width,
            "signed": signed,
            "kind": kind,
        }
        entry["top"] = top
        if top:
            entry["direction"] = direction
        if kind == "reg" or init != "0":
            entry["init"] = init
        if array is not None:
            entry["array"] = array
        if reset is not None:
            entry["reset"] = reset
        self.vars.append(entry)
        if top:
            self.outputs.append(vid)
        return vid

    def op(self, name, width, args, *, signed=False, dst=None, loc=None,
           **extra):
        oid = len(self.ops)
        entry = {
            "id": oid,
            "op": name,
            "width": width,
            "signed": signed,
            "args": list(args),
        }
        if dst is not None:
            entry["dst"] = dst
        if loc is not None:
            entry["loc"] = loc
        entry.update(extra)
        self.ops.append(entry)
        return oid

    def const(self, value, width, *, signed=False, loc=None):
        return self.op("const", width, [], signed=signed, value=str(value),
                       loc=loc)

    def read(self, var, *, width=None, signed=None, loc=None):
        decl = self.vars[var]
        return self.op(
            "var",
            decl["width"] if width is None else width,
            [],
            signed=decl["signed"] if signed is None else signed,
            var=var,
            loc=loc,
        )

    def reg_next(self, reg, value, *, loc=None):
        return self.op("reg_next", self.vars[reg]["width"], [value], reg=reg,
                       loc=loc)

    def drive(self, var, value):
        self.drivers.append({"var": var, "op": value})
        self.ops[value]["dst"] = var

    def finish(self):
        self.stats = {
            "n_vars": len(self.vars),
            "n_ops": len(self.ops),
            "n_regs": sum(1 for v in self.vars if v["kind"] == "reg"),
            "n_mems": sum(1 for v in self.vars if v["kind"] == "mem"),
            "max_width": max((v["width"] for v in self.vars), default=0),
            "unsupported": [],
        }
        return {
            "format": "gsim-sv-ir",
            "version": 1,
            "design": self.design,
            "clock": "clock",
            "reset": "reset",
            "reset_active_high": True,
            "vars": self.vars,
            "ops": self.ops,
            "drivers": self.drivers,
            "outputs": self.outputs,
            "stats": self.stats,
        }


def io_vars(b, *, data_inputs, output_widths):
    """Create clock/reset, data inputs and outputs; return their ids."""
    ids = {}
    ids["clock"] = b.var("clock", 1, kind="input", top=True, direction="input")
    ids["reset"] = b.var("reset", 1, kind="input", top=True, direction="input")
    for name, width, signed in data_inputs:
        ids[name] = b.var(name, width, signed=signed, kind="input", top=True,
                          direction="input")
    for name, width, signed, is_reg in output_widths:
        if is_reg:
            ids[name] = b.var(name, width, signed=signed, kind="reg", top=True,
                              direction="output")
        else:
            ids[name] = b.var(name, width, signed=signed, kind="output",
                              top=True, direction="output")
    return ids


def case_blocking_nba(b):
    v = io_vars(
        b,
        data_inputs=[("a", 8, False), ("b", 8, False)],
        output_widths=[
            ("q", 8, False, True),
            ("r", 8, False, True),
            ("s", 8, False, True),
            ("y", 8, False, False),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vrst = b.read(v["reset"])
    vq = b.read(v["q"])
    t = b.op("add", 8, [va, vb])
    one = b.const(1, 8)
    r_next = b.op("add", 8, [vq, one])
    s_next = b.op("add", 8, [t, one])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, t])
    rm = b.op("mux", 8, [vrst, zero, r_next])
    sm = b.op("mux", 8, [vrst, zero, s_next])
    b.reg_next(v["q"], q_next)
    b.reg_next(v["r"], rm)
    b.reg_next(v["s"], sm)
    vr = b.read(v["r"])
    vs = b.read(v["s"])
    x1 = b.op("xor", 8, [vq, vr])
    y = b.op("xor", 8, [x1, vs])
    b.drive(v["y"], y)
    return b


def case_reset_mux(b):
    v = io_vars(
        b,
        data_inputs=[("en", 1, False), ("d", 8, False)],
        output_widths=[
            ("cnt", 8, False, True),
            ("hold", 8, False, True),
            ("y", 8, False, False),
        ],
    )
    vrst = b.read(v["reset"])
    ven = b.read(v["en"])
    vd = b.read(v["d"])
    vcnt = b.read(v["cnt"])
    vhold = b.read(v["hold"])
    one = b.const(1, 8)
    cnt_inc = b.op("add", 8, [vcnt, one])
    cnt_en = b.op("mux", 8, [ven, cnt_inc, vcnt])
    rst_a5 = b.const(0xA5, 8)
    cnt_next = b.op("mux", 8, [vrst, rst_a5, cnt_en])
    rst_7 = b.const(7, 8)
    hold_en = b.op("mux", 8, [ven, vd, vhold])
    hold_next = b.op("mux", 8, [vrst, rst_7, hold_en])
    b.reg_next(v["cnt"], cnt_next)
    b.reg_next(v["hold"], hold_next)
    y = b.op("add", 8, [vcnt, vhold])
    b.drive(v["y"], y)
    return b


def case_if_case(b):
    v = io_vars(
        b,
        data_inputs=[("sel", 3, False), ("a", 8, False), ("b", 8, False)],
        output_widths=[
            ("q", 8, False, True),
            ("y", 8, False, False),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vsel = b.read(v["sel"])
    vrst = b.read(v["reset"])
    vq = b.read(v["q"])
    c11 = b.const(0x11, 8)
    sub_ab = b.op("sub", 8, [va, vb])
    eq = b.op("eq", 1, [va, vb])
    sub_ba = b.op("sub", 8, [vb, va])
    not_eq = b.op("mux", 8, [eq, c11, sub_ba])
    gt = b.op("gt", 1, [va, vb])
    ifout = b.op("mux", 8, [gt, sub_ab, not_eq])
    c0 = b.const(0, 3)
    s0 = b.op("eq", 1, [vsel, c0])
    add_ab = b.op("add", 8, [va, vb])
    c1 = b.const(1, 3)
    s1 = b.op("eq", 1, [vsel, c1])
    xor_ab = b.op("xor", 8, [va, vb])
    c2 = b.const(2, 3)
    s2 = b.op("eq", 1, [vsel, c2])
    and_ab = b.op("and", 8, [va, vb])
    c5a = b.const(0x5A, 8)
    case_d = b.op("mux", 8, [s2, and_ab, c5a])
    case_1 = b.op("mux", 8, [s1, xor_ab, case_d])
    caseout = b.op("mux", 8, [s0, add_ab, case_1])
    bit2 = b.op("slice", 1, [va], lsb=2)
    bit1 = b.op("slice", 1, [va], lsb=1)
    c80 = b.const(0x80, 8)
    c40 = b.const(0x40, 8)
    c01 = b.const(0x01, 8)
    z_low = b.op("mux", 8, [bit1, c40, c01])
    zout = b.op("mux", 8, [bit2, c80, z_low])
    x1 = b.op("xor", 8, [ifout, caseout])
    y = b.op("xor", 8, [x1, zout])
    b.drive(v["y"], y)
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, y])
    b.reg_next(v["q"], q_next)
    return b


def case_arith_signed(b):
    v = io_vars(
        b,
        data_inputs=[
            ("sa", 8, True),
            ("sb", 8, True),
            ("ua", 8, False),
            ("ub", 8, False),
            ("sh", 3, False),
        ],
        output_widths=[
            ("qs", 8, True, True),
            ("qu", 8, False, True),
            ("lt_s", 1, False, False),
            ("lt_u", 1, False, False),
            ("shl_o", 8, False, False),
            ("shr_o", 8, False, False),
            ("sar_o", 8, False, False),
        ],
    )
    vsa = b.read(v["sa"])
    vsb = b.read(v["sb"])
    vua = b.read(v["ua"])
    vub = b.read(v["ub"])
    vsh = b.read(v["sh"])
    vrst = b.read(v["reset"])
    vqs = b.read(v["qs"])
    vqu = b.read(v["qu"])
    div_s = b.op("div", 8, [vsa, vsb], signed=True)
    mod_s = b.op("mod", 8, [vsa, vsb], signed=True)
    div_u = b.op("div", 8, [vua, vub])
    mod_u = b.op("mod", 8, [vua, vub])
    qs_val = b.op("add", 8, [div_s, mod_s], signed=True)
    qu_val = b.op("add", 8, [div_u, mod_u])
    lt_s = b.op("lt", 1, [vsa, vsb], signed=True)
    lt_u = b.op("lt", 1, [vua, vub])
    shl_o = b.op("shl", 8, [vua, vsh])
    shr_o = b.op("shr", 8, [vua, vsh])
    sar_o = b.op("sar", 8, [vsa, vsh], signed=True)
    b.drive(v["lt_s"], lt_s)
    b.drive(v["lt_u"], lt_u)
    b.drive(v["shl_o"], shl_o)
    b.drive(v["shr_o"], shr_o)
    b.drive(v["sar_o"], sar_o)
    zero = b.const(0, 8)
    qs_next = b.op("mux", 8, [vrst, zero, qs_val], signed=True)
    qu_next = b.op("mux", 8, [vrst, zero, qu_val])
    b.reg_next(v["qs"], qs_next)
    b.reg_next(v["qu"], qu_next)
    return b


def case_concat_slice(b):
    v = io_vars(
        b,
        data_inputs=[
            ("a", 8, False),
            ("b", 8, False),
            ("nib", 4, False),
            ("idx", 3, False),
        ],
        output_widths=[
            ("cat", 16, False, False),
            ("sl", 4, False, False),
            ("rep", 16, False, False),
            ("q", 8, False, True),
            ("y", 8, False, False),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vnib = b.read(v["nib"])
    vidx = b.read(v["idx"])
    vrst = b.read(v["reset"])
    vq = b.read(v["q"])
    cat = b.op("concat", 16, [va, vb])
    b.drive(v["cat"], cat)
    shifted = b.op("shr", 8, [vb, vidx])
    sl = b.op("slice", 4, [shifted], lsb=0)
    b.drive(v["sl"], sl)
    rep = b.op("replicate", 16, [vnib], count=4)
    b.drive(v["rep"], rep)
    q_low = b.op("slice", 4, [vq], lsb=0)
    q_next_val = b.op("concat", 8, [q_low, vnib])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, q_next_val])
    b.reg_next(v["q"], q_next)
    cat_low = b.op("slice", 8, [cat], lsb=0)
    sl8 = b.op("zext", 8, [sl])
    rep_low = b.op("slice", 8, [rep], lsb=0)
    x1 = b.op("xor", 8, [vq, cat_low])
    x2 = b.op("xor", 8, [x1, sl8])
    y = b.op("xor", 8, [x2, rep_low])
    b.drive(v["y"], y)
    return b


def case_mem_rw(b):
    v = io_vars(
        b,
        data_inputs=[
            ("we", 1, False),
            ("addr", 4, False),
            ("wdata", 8, False),
            ("raddr", 4, False),
        ],
        output_widths=[
            ("rdata", 8, False, False),
            ("q", 8, False, True),
        ],
    )
    mem = b.var("mem", 8, kind="mem", array={"depth": 16})
    vwe = b.read(v["we"])
    vaddr = b.read(v["addr"])
    vwdata = b.read(v["wdata"])
    vraddr = b.read(v["raddr"])
    vrst = b.read(v["reset"])
    vq = b.read(v["q"])
    rdata = b.op("mem_read", 8, [vraddr], mem=mem)
    b.drive(v["rdata"], rdata)
    b.op("mem_write", 8, [vaddr, vwdata, vwe], mem=mem)
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, rdata])
    b.reg_next(v["q"], q_next)
    return b


def case_pipeline(b):
    v = io_vars(
        b,
        data_inputs=[("a", 8, False), ("b", 8, False)],
        output_widths=[
            ("p0", 8, False, True),
            ("p1", 8, False, True),
            ("p2", 8, False, True),
        ],
    )
    s0 = b.var("s0", 8, kind="reg")
    s1 = b.var("s1", 8, kind="reg")
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vrst = b.read(v["reset"])
    vp0 = b.read(v["p0"])
    vp1 = b.read(v["p1"])
    vs0 = b.read(s0)
    vs1 = b.read(s1)
    p0_val = b.op("add", 8, [va, vb])
    s0_val = b.op("xor", 8, [va, vb])
    p1_val = b.op("add", 8, [vp0, vs0])
    s1_val = b.op("sub", 8, [vp0, vs0])
    p2_val = b.op("add", 8, [vp1, vs1])
    zero = b.const(0, 8)
    b.reg_next(v["p0"], b.op("mux", 8, [vrst, zero, p0_val]))
    b.reg_next(s0, b.op("mux", 8, [vrst, zero, s0_val]))
    b.reg_next(v["p1"], b.op("mux", 8, [vrst, zero, p1_val]))
    b.reg_next(s1, b.op("mux", 8, [vrst, zero, s1_val]))
    b.reg_next(v["p2"], b.op("mux", 8, [vrst, zero, p2_val]))
    return b


def case_dormant_branch(b):
    v = io_vars(
        b,
        data_inputs=[
            ("mode", 1, False),
            ("a", 8, False),
            ("b", 8, False),
        ],
        output_widths=[
            ("q", 8, False, True),
            ("y", 8, False, False),
        ],
    )
    vmode = b.read(v["mode"])
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vrst = b.read(v["reset"])
    vq = b.read(v["q"])
    mul = b.op("mul", 8, [va, vb])
    add = b.op("add", 8, [va, vb])
    rare = b.op("mux", 8, [vmode, mul, add])
    q_plus = b.op("add", 8, [vq, rare])
    b.drive(v["y"], q_plus)
    q_xor = b.op("xor", 8, [vq, rare])
    q_mode = b.op("mux", 8, [vmode, q_plus, q_xor])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, q_mode])
    b.reg_next(v["q"], q_next)
    return b


def case_casez_priority(b):
    v = io_vars(
        b,
        data_inputs=[("sel", 2, False)],
        output_widths=[("q", 8, False, True)],
    )
    vsel = b.read(v["sel"])
    vrst = b.read(v["reset"])
    m0 = b.op("slice", 1, [vsel], lsb=1)
    m1 = b.op("eq", 1, [vsel, b.const(3, 2)])
    m2 = b.op("eq", 1, [vsel, b.const(1, 2)])
    c11 = b.const(0x11, 8)
    c22 = b.const(0x22, 8)
    c33 = b.const(0x33, 8)
    c44 = b.const(0x44, 8)
    low = b.op("mux", 8, [m2, c33, c44])
    mid = b.op("mux", 8, [m1, c22, low])
    high = b.op("mux", 8, [m0, c11, mid])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, high])
    b.reg_next(v["q"], q_next)
    return b


def case_unary_reduce(b):
    v = io_vars(
        b,
        data_inputs=[("a", 8, True), ("b", 8, False)],
        output_widths=[
            ("neg_o", 8, False, False),
            ("not_o", 8, False, False),
            ("mul_o", 8, False, False),
            ("redand_o", 1, False, False),
            ("redor_o", 1, False, False),
            ("redxor_o", 1, False, False),
            ("land_o", 1, False, False),
            ("lor_o", 1, False, False),
            ("lnot_o", 1, False, False),
            ("q", 8, False, True),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vrst = b.read(v["reset"])
    neg_o = b.op("neg", 8, [va], signed=True)
    not_o = b.op("not", 8, [vb])
    mul_o = b.op("mul", 8, [vb, vb])
    redand_o = b.op("redand", 1, [vb])
    redor_o = b.op("redor", 1, [vb])
    redxor_o = b.op("redxor", 1, [vb])
    land_o = b.op("logand", 1, [va, vb])
    lor_o = b.op("logor", 1, [va, vb])
    lnot_o = b.op("lognot", 1, [va])
    b.drive(v["neg_o"], neg_o)
    b.drive(v["not_o"], not_o)
    b.drive(v["mul_o"], mul_o)
    b.drive(v["redand_o"], redand_o)
    b.drive(v["redor_o"], redor_o)
    b.drive(v["redxor_o"], redxor_o)
    b.drive(v["land_o"], land_o)
    b.drive(v["lor_o"], lor_o)
    b.drive(v["lnot_o"], lnot_o)
    x1 = b.op("xor", 8, [neg_o, not_o])
    x2 = b.op("xor", 8, [x1, mul_o])
    x3 = b.op("xor", 8, [x2, b.op("zext", 8, [redxor_o])])
    x4 = b.op("xor", 8, [x3, b.op("zext", 8, [land_o])])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, x4])
    b.reg_next(v["q"], q_next)
    return b


def case_sext_mixed(b):
    v = io_vars(
        b,
        data_inputs=[
            ("sa", 4, True),
            ("ua", 4, False),
            ("d", 8, False),
        ],
        output_widths=[
            ("sx", 8, True, False),
            ("lt_neg", 1, False, False),
            ("lt_u", 1, False, False),
            ("q", 8, False, True),
        ],
    )
    vsa = b.read(v["sa"])
    vua = b.read(v["ua"])
    vd = b.read(v["d"])
    vrst = b.read(v["reset"])
    sx = b.op("sext", 8, [vsa], signed=True)
    lt_neg = b.op("lt", 1, [vsa, b.const(0, 4)], signed=True)
    lt_u = b.op("lt", 1, [vua, b.const(9, 4)])
    b.drive(v["sx"], sx)
    b.drive(v["lt_neg"], lt_neg)
    b.drive(v["lt_u"], lt_u)
    s1 = b.op("add", 8, [sx, vd])
    q_val = b.op("add", 8, [s1, b.op("zext", 8, [lt_neg])])
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, q_val])
    b.reg_next(v["q"], q_next)
    return b


def case_comb_multiwrite(b):
    v = io_vars(
        b,
        data_inputs=[
            ("sel", 1, False),
            ("a", 8, False),
            ("b", 8, False),
        ],
        output_widths=[
            ("y", 8, False, False),
            ("q", 8, False, True),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vsel = b.read(v["sel"])
    vrst = b.read(v["reset"])
    t1 = b.op("add", 8, [va, vb])
    t2 = b.op("xor", 8, [t1, b.const(0x5A, 8)])
    t3 = b.op("add", 8, [t2, b.const(1, 8)])
    y = b.op("mux", 8, [vsel, t3, t2])
    b.drive(v["y"], y)
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, y])
    b.reg_next(v["q"], q_next)
    return b


def case_always_star(b):
    v = io_vars(
        b,
        data_inputs=[("a", 8, False), ("b", 8, False)],
        output_widths=[
            ("y", 8, False, False),
            ("q", 8, False, True),
        ],
    )
    va = b.read(v["a"])
    vb = b.read(v["b"])
    vrst = b.read(v["reset"])
    y = b.op("and", 8, [va, vb])
    b.drive(v["y"], y)
    zero = b.const(0, 8)
    q_next = b.op("mux", 8, [vrst, zero, y])
    b.reg_next(v["q"], q_next)
    return b


CASES = {
    "blocking_nba": case_blocking_nba,
    "reset_mux": case_reset_mux,
    "if_case": case_if_case,
    "arith_signed": case_arith_signed,
    "concat_slice": case_concat_slice,
    "mem_rw": case_mem_rw,
    "pipeline": case_pipeline,
    "dormant_branch": case_dormant_branch,
    "casez_priority": case_casez_priority,
    "unary_reduce": case_unary_reduce,
    "sext_mixed": case_sext_mixed,
    "comb_multiwrite": case_comb_multiwrite,
    "always_star": case_always_star,
}


def main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(here, "fixtures")
    os.makedirs(out_dir, exist_ok=True)
    selected = argv[1:] or sorted(CASES)
    for name in selected:
        if name not in CASES:
            print(f"unknown case {name}", file=sys.stderr)
            return 2
        builder = Builder(name)
        CASES[name](builder)
        ir = builder.finish()
        path = os.path.join(out_dir, name + ".ir.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(ir, handle, indent=2, sort_keys=False)
            handle.write("\n")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
