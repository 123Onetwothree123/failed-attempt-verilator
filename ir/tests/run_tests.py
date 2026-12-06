#!/usr/bin/env python3
"""Synthetic SV suite: extract, validate, and differentially run each IR case.

For every ir/tests/sv/<case>.sv the runner extracts the IR through the
Verilator JSON frontend, validates it, executes it with a small reference
interpreter, and compares every listed output against Icarus Verilog on the
same input trace from ir/tests/cases/<case>.json.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
IR_DIR = os.path.dirname(HERE)
sys.path.insert(0, IR_DIR)

import validate as ir_validate

MASK64 = (1 << 64) - 1


def mask(value, width):
    if width <= 0:
        return 0
    return value & ((1 << width) - 1)


def sext(value, width):
    if width <= 0:
        return 0
    value &= (1 << width) - 1
    if value & (1 << (width - 1)):
        return value - (1 << width)
    return value


class Interp:
    def __init__(self, ir):
        self.ir = ir
        self.var_by_id = {v["id"]: v for v in ir["vars"]}
        self.op_by_id = {o["id"]: o for o in ir["ops"]}
        self.drivers = {d["var"]: d["op"] for d in ir["drivers"]}
        self.inputs = {}
        self.regs = {}
        self.mems = {}
        self.vals = {}
        self.reg_next = {}
        self.mem_pending = {}
        for v in ir["vars"]:
            if v["kind"] == "reg":
                self.regs[v["id"]] = mask(int(v.get("init", "0")), v["width"])
            elif v["kind"] == "input":
                self.inputs[v["id"]] = 0
            elif v["kind"] == "mem":
                self.mems[v["id"]] = [0] * v["array"]["depth"]

    def set_input(self, vid, value):
        self.inputs[vid] = mask(value, self.var_by_id[vid]["width"])

    def read(self, oid):
        op = self.op_by_id[oid]
        if op["op"] == "const":
            return mask(int(op["value"]), op["width"])
        return self.vals.get(oid, 0)

    def read_output(self, vid):
        v = self.var_by_id[vid]
        if v["kind"] == "input":
            return self.inputs[vid]
        if v["kind"] == "reg":
            return self.regs[vid]
        drv = self.drivers.get(vid)
        return self.vals.get(drv, 0) if drv is not None else 0

    def step(self):
        self._settle()
        for op in self.ir["ops"]:
            if op["op"] == "reg_next":
                v = self.var_by_id[op["reg"]]
                val = mask(self.read(op["args"][0]), v["width"])
                self.regs[op["reg"]] = val
        for op in self.ir["ops"]:
            if op["op"] == "mem_write":
                pending = self.mem_pending.get(op["id"])
                if pending is not None:
                    addr, data = pending
                    mem = self.mems[op["mem"]]
                    if addr < len(mem):
                        mem[addr] = mask(data, self.var_by_id[op["mem"]]["width"])
        self._settle()

    def _settle(self):
        for op in self.ir["ops"]:
            name = op["op"]
            if name == "const":
                continue
            if name == "var":
                v = self.var_by_id[op["var"]]
                if v["kind"] == "reg":
                    self.vals[op["id"]] = self.regs[op["var"]]
                else:
                    self.vals[op["id"]] = self.inputs[op["var"]]
            elif name == "reg_next":
                continue
            elif name == "mem_read":
                addr = self.read(op["args"][0])
                mem = self.mems[op["mem"]]
                val = mem[addr] if addr < len(mem) else 0
                self.vals[op["id"]] = mask(val, op["width"])
            elif name == "mem_write":
                addr = self.read(op["args"][0])
                data = self.read(op["args"][1])
                en = self.read(op["args"][2])
                self.mem_pending[op["id"]] = (addr, data) if en else None
            elif name in ("fwrite", "display", "finish"):
                continue
            elif name == "unsupported":
                raise RuntimeError("unsupported op %d: %s"
                                   % (op["id"], op.get("reason")))
            else:
                self.vals[op["id"]] = self._eval(op)

    def _eval(self, op):
        a = lambda i: self.read(op["args"][i])
        w = op["width"]
        name = op["op"]
        if name == "not":
            return mask(~a(0), w)
        if name == "neg":
            return mask(-a(0), w)
        if name == "and":
            return mask(a(0) & a(1), w)
        if name == "or":
            return mask(a(0) | a(1), w)
        if name == "xor":
            return mask(a(0) ^ a(1), w)
        if name == "add":
            return mask(a(0) + a(1), w)
        if name == "sub":
            return mask(a(0) - a(1), w)
        if name == "mul":
            return mask(a(0) * a(1), w)
        if name == "div":
            x, y = a(0), a(1)
            if op.get("signed"):
                x = sext(x, self.op_by_id[op["args"][0]]["width"])
                y = sext(y, self.op_by_id[op["args"][1]]["width"])
            if y == 0:
                return 0
            q = abs(x) // abs(y)
            if (x < 0) != (y < 0):
                q = -q
            return mask(q, w)
        if name == "mod":
            x, y = a(0), a(1)
            if op.get("signed"):
                x = sext(x, self.op_by_id[op["args"][0]]["width"])
                y = sext(y, self.op_by_id[op["args"][1]]["width"])
            if y == 0:
                return 0
            q = abs(x) // abs(y)
            if (x < 0) != (y < 0):
                q = -q
            return mask(x - q * y, w)
        if name == "shl":
            s = a(1)
            return 0 if s >= w else mask(a(0) << s, w)
        if name == "shr":
            s = a(1)
            return 0 if s >= w else mask(a(0) >> s, w)
        if name == "sar":
            aw = self.op_by_id[op["args"][0]]["width"]
            s = a(1)
            x = sext(a(0), aw)
            if s >= w:
                return mask(-1 if x < 0 else 0, w)
            return mask(x >> s, w)
        if name in ("eq", "ne", "lt", "le", "gt", "ge"):
            x, y = a(0), a(1)
            if name in ("lt", "le", "gt", "ge") and op.get("signed"):
                x = sext(x, self.op_by_id[op["args"][0]]["width"])
                y = sext(y, self.op_by_id[op["args"][1]]["width"])
            res = {"eq": x == y, "ne": x != y, "lt": x < y, "le": x <= y,
                   "gt": x > y, "ge": x >= y}[name]
            return 1 if res else 0
        if name == "logand":
            return 1 if (a(0) and a(1)) else 0
        if name == "logor":
            return 1 if (a(0) or a(1)) else 0
        if name == "lognot":
            return 0 if a(0) else 1
        if name == "redand":
            aw = self.op_by_id[op["args"][0]]["width"]
            return 1 if a(0) == mask(-1, aw) else 0
        if name == "redor":
            return 1 if a(0) else 0
        if name == "redxor":
            return (bin(a(0)).count("1") & 1)
        if name == "mux":
            return a(1) if a(0) else a(2)
        if name == "concat":
            res = 0
            for oid in op["args"]:
                res = (res << self.op_by_id[oid]["width"]) | self.read(oid)
            return mask(res, w)
        if name == "slice":
            return mask(a(0) >> op["lsb"], w)
        if name == "sext":
            aw = self.op_by_id[op["args"][0]]["width"]
            return mask(sext(a(0), aw), w)
        if name == "zext":
            return mask(a(0), w)
        if name == "replicate":
            res = 0
            aw = self.op_by_id[op["args"][0]]["width"]
            for _ in range(op["count"]):
                res = (res << aw) | a(0)
            return mask(res, w)
        raise RuntimeError("interpreter missing op %s" % name)


def value_of(x):
    if isinstance(x, str):
        return int(x, 0)
    return int(x)


def build_cycles(case, ir):
    inputs = [v for v in ir["vars"]
              if v.get("top") and v.get("direction") == "input"
              and v["name"] != ir["clock"]]
    by_name = {v["name"]: v for v in inputs}
    cycles = []
    for _ in range(int(case.get("reset_cycles", 0))):
        cycles.append({"reset": 1})
    for vec in case.get("vectors", []):
        row = {"reset": 0}
        row.update(vec)
        cycles.append(row)
    return inputs, by_name, cycles


def make_testbench(path, ir, inputs, ncycles, compare):
    lines = ["`timescale 1ns/1ps", "module tb;", "  reg clock;"]
    for v in inputs:
        lines.append("  reg [%d:0] in_%s;" % (v["width"] - 1, v["name"]))
    by_name = {v["name"]: v for v in ir["vars"] if v.get("top")}
    outputs = [by_name[name] for name in compare]
    for v in outputs:
        lines.append("  wire [%d:0] out_%s;" % (v["width"] - 1, v["name"]))
    conns = [".clock(clock)"]
    for v in inputs:
        conns.append(".%s(in_%s)" % (v["name"], v["name"]))
    for v in outputs:
        conns.append(".%s(out_%s)" % (v["name"], v["name"]))
    lines.append("  top dut(%s);" % ", ".join(conns))
    maxw = max([1] + [v["width"] for v in inputs])
    n = max(1, len(inputs) * ncycles)
    lines.append("  reg [%d:0] vec [0:%d];" % (maxw - 1, n - 1))
    lines.append("  integer i;")
    lines.append("  initial begin")
    lines.append('    $readmemh("vec.mem", vec);')
    lines.append("    for (i = 0; i < %d; i = i + 1) begin" % ncycles)
    lines.append("      clock = 0;")
    for k, v in enumerate(inputs):
        lines.append("      in_%s = vec[i * %d + %d];"
                     % (v["name"], len(inputs), k))
    lines.append("      #1;")
    lines.append("      clock = 1;")
    lines.append("      #1;")
    fmt = " ".join(["%h"] * len(outputs))
    args = ", ".join("out_%s" % v["name"] for v in outputs)
    lines.append('      $display("C %%0d %s", i, %s);' % (fmt, args))
    lines.append("      #1;")
    lines.append("    end")
    lines.append("    $finish;")
    lines.append("  end")
    lines.append("endmodule")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def run_case(name, sv, case_path, args):
    with open(case_path, "r", encoding="utf-8") as f:
        case = json.load(f)
    build = os.path.join(HERE, "build", name)
    if os.path.isdir(build):
        shutil.rmtree(build)
    os.makedirs(build)
    objdir = os.path.join(build, "obj")
    ir_path = os.path.join(build, "%s.ir.json" % name)
    stats_path = os.path.join(build, "%s.stats.json" % name)
    xcmd = [sys.executable, os.path.join(IR_DIR, "extract.py"),
            "--verilator-json", "--top", case.get("top", "top"),
            "--outdir", objdir, "--out", ir_path,
            "--stats-out", stats_path, sv]
    res = subprocess.run(xcmd, cwd=build, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return ["extract failed: %s" % (res.stderr.strip() or res.stdout.strip())]
    with open(ir_path, "r", encoding="utf-8") as f:
        ir = json.load(f)
    errs = ir_validate.validate(ir)
    if errs:
        return ["validation: %s" % e for e in errs[:10]]

    facts = case.get("facts") or {}
    hist = ir["stats"].get("op_hist", {})
    for op in facts.get("has_ops", []):
        if hist.get(op, 0) < 1:
            errs.append("fact: missing op %s" % op)
    for op, count in (facts.get("min_ops") or {}).items():
        if hist.get(op, 0) < count:
            errs.append("fact: %s count %d < %d"
                        % (op, hist.get(op, 0), count))
    if "min_max_width" in facts and \
            ir["stats"].get("max_width", 0) < facts["min_max_width"]:
        errs.append("fact: max_width %d < %d"
                    % (ir["stats"].get("max_width", 0),
                       facts["min_max_width"]))
    for sub in facts.get("var_name_contains", []):
        if not any(sub in v["name"] for v in ir["vars"]):
            errs.append("fact: no var name contains %r" % sub)

    inputs, by_name, cycles = build_cycles(case, ir)
    for row in cycles:
        for k in row:
            if k != "reset" and k not in by_name:
                errs.append("trace drives unknown input %r" % k)
    if errs:
        return errs

    interp = Interp(ir)
    compare = case.get("compare") or [v["name"] for v in ir["vars"]
                                      if v.get("top")
                                      and v.get("direction") == "output"]
    out_ids = {v["name"]: v["id"] for v in ir["vars"] if v.get("top")}
    for name_ in compare:
        if name_ not in out_ids:
            errs.append("compare names unknown port %r" % name_)
    if errs:
        return errs

    ir_rows = []
    for row in cycles:
        for v in inputs:
            interp.set_input(v["id"], mask(value_of(row.get(v["name"], 0)),
                                           v["width"]))
        interp.set_input(out_ids[ir["clock"]], 0)
        if "reset" in out_ids:
            interp.set_input(out_ids["reset"], row.get("reset", 0))
        interp.step()
        ir_rows.append({n: interp.read_output(out_ids[n]) for n in compare})

    if args.no_oracle or shutil.which("iverilog") is None:
        if not args.no_oracle:
            sys.stderr.write("%s: iverilog not found, oracle skipped\n" % name)
        return errs

    tb = os.path.join(build, "tb.sv")
    make_testbench(tb, ir, inputs, len(cycles), compare)
    with open(os.path.join(build, "vec.mem"), "w", encoding="utf-8") as f:
        for row in cycles:
            for v in inputs:
                val = mask(value_of(row.get(v["name"], 0)), v["width"])
                digits = (v["width"] + 3) // 4
                f.write(("%0*x\n" % (digits, val)))
    cmd = ["iverilog", "-g2012", "-o", "sim", "tb.sv", sv]
    res = subprocess.run(cmd, cwd=build, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return ["iverilog failed: %s" % res.stderr.strip()]
    res = subprocess.run(["vvp", "sim"], cwd=build, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return ["vvp failed: %s" % res.stderr.strip()]
    orows = []
    out_width = {v["name"]: v["width"] for v in ir["vars"]
                 if v.get("top") and v.get("direction") == "output"}
    for line in res.stdout.splitlines():
        parts = line.split()
        if not parts or parts[0] != "C":
            continue
        vals = {}
        for key, text in zip(compare, parts[2:]):
            if any(ch in text.lower() for ch in "xz"):
                vals[key] = None
            else:
                vals[key] = mask(int(text, 16), out_width[key])
        orows.append(vals)
    if len(orows) != len(cycles):
        return ["oracle emitted %d cycles, expected %d"
                % (len(orows), len(cycles))]
    for i, (want, got) in enumerate(zip(orows, ir_rows)):
        for key in compare:
            if want.get(key) is None:
                continue
            if want[key] != got[key]:
                errs.append("mismatch cycle %d %s oracle=%d ir=%d"
                            % (i, key, want[key], got[key]))
                break
        if errs:
            break
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-oracle", action="store_true")
    ap.add_argument("cases", nargs="*")
    args = ap.parse_args(argv)
    svdir = os.path.join(HERE, "sv")
    casedir = os.path.join(HERE, "cases")
    if args.cases:
        names = args.cases
    else:
        names = sorted(f[:-3] for f in os.listdir(svdir) if f.endswith(".sv"))
    failed = 0
    for name in names:
        sv = os.path.join(svdir, name + ".sv")
        case = os.path.join(casedir, name + ".json")
        if not os.path.exists(sv) or not os.path.exists(case):
            print("MISSING %s" % name)
            failed += 1
            continue
        errs = run_case(name, sv, case, args)
        if errs:
            failed += 1
            print("FAIL %s" % name)
            for e in errs[:8]:
                print("  %s" % e)
        else:
            print("PASS %s" % name)
    print("%d/%d passed" % (len(names) - failed, len(names)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
