#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026-2026 Wilson Snyder
# SPDX-License-Identifier: LGPL-3.0-only OR Artistic-2.0

"""Differential driver: generated C++ model versus the reference interpreter.

Builds a model for an IR file, drives a deterministic cycle plan through the
generated binary and through ``gen.interp``, and compares the printed traces
and any side-effect output.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gen import codegen, interp, ir as ir_mod


def _value(seed, name, epoch, width):
    lanes = max(1, (width + 63) // 64)
    value = 0
    for i in range(lanes):
        h = hashlib.sha256(("%d:%s:%d:%d" % (seed, name, epoch, i)).encode())
        value |= int.from_bytes(h.digest()[:8], "little") << (64 * i)
    if width >= 1:
        value &= (1 << width) - 1
    return value


def _top_inputs(ir):
    by_id = {v.id: v for v in ir.vars}
    out = []
    for vid in ir.outputs:
        v = by_id[vid]
        if v.kind == "input":
            out.append(v)
    return out


def _plan(ir, cycles, seed, hold):
    inputs = _top_inputs(ir)
    actions = []
    for cycle in range(cycles):
        for index, v in enumerate(inputs):
            if v.name == ir.clock:
                value = cycle & 1
            elif v.name == ir.reset:
                value = 1 if cycle < 2 else 0
            else:
                period = hold if hold > 0 else (3 + (index % 3))
                epoch = cycle // period
                value = _value(seed, v.name, epoch, v.width)
            actions.append(("set", v, value))
        actions.append(("step", None, None))
        actions.append(("print", None, None))
    return actions


def _trace_value(value, width):
    lanes = max(1, (width + 63) // 64)
    value &= (1 << width) - 1 if width > 0 else 0
    return "0x%0*x" % (lanes * 16, value)


def _interp_trace(ir, actions):
    it = interp.Interp(ir)
    out_buf = StringIO()
    err_buf = StringIO()
    trace = []
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        for kind, v, value in actions:
            if kind == "set":
                it.set_input(v.id, value)
            elif kind == "step":
                it.step()
            else:
                parts = ["cycle %d" % it.cycle]
                for vid in ir.outputs:
                    var = ir.var(vid)
                    parts.append("%s=%s" % (var.name,
                                            _trace_value(it.read_output(vid),
                                                         var.width)))
                parts.append("finished=%d" % (1 if it.finished else 0))
                trace.append(" ".join(parts))
    return trace, out_buf.getvalue(), err_buf.getvalue()


def _write_plan(path, actions):
    with open(path, "w") as f:
        for kind, v, value in actions:
            if kind == "set":
                lanes = max(1, (v.width + 63) // 64)
                words = []
                for i in range(lanes):
                    words.append("%x" % ((value >> (64 * i)) & ((1 << 64) - 1)))
                f.write("setx %s %s\n" % (v.name, " ".join(words)))
            elif kind == "step":
                f.write("step\n")
            else:
                f.write("print\n")


def run(ir_path, cap, cycles, seed, out_dir=None, golden=None, keep=False,
        hold=0, profile=False):
    ir = ir_mod.load_ir(ir_path)
    work = out_dir or tempfile.mkdtemp(prefix="gsim-synth-", dir="/tmp/opencode")
    os.makedirs(work, exist_ok=True)
    model_dir = os.path.join(work, "model")
    model = codegen.generate(ir, model_dir, cap=cap, profile=profile)
    plan_path = os.path.join(work, "plan.txt")
    actions = _plan(ir, cycles, seed, hold)
    _write_plan(plan_path, actions)

    here = os.path.dirname(os.path.abspath(__file__))
    binary = os.path.join(work, "synth")
    cmd = [os.environ.get("CXX", "g++"), "-O3", "-std=c++17", "-I", model_dir,
           os.path.join(model_dir, "model.cpp"),
           os.path.join(here, "synth_main.cpp"), "-o", binary]
    if profile:
        cmd.insert(1, "-DGSIM_PROFILE=1")
    subprocess.run(cmd, check=True)
    proc = subprocess.run([binary, plan_path], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="latin-1")

    cpp_trace = []
    cpp_side = []
    profile_line = None
    for line in proc.stdout.splitlines():
        if line.startswith("cycle "):
            cpp_trace.append(line)
        elif line.startswith("profile "):
            profile_line = line
        else:
            cpp_side.append(line)
    cpp_side_text = "\n".join(cpp_side)
    if cpp_side:
        cpp_side_text += "\n"

    ref_trace, ref_out, ref_err = _interp_trace(ir, actions)
    expected = ref_trace
    if golden:
        with open(golden) as f:
            expected = f.read().splitlines()

    ok = True
    if cpp_trace != expected:
        ok = False
        print("TRACE MISMATCH")
        for i in range(max(len(cpp_trace), len(expected))):
            a = cpp_trace[i] if i < len(cpp_trace) else "<missing>"
            b = expected[i] if i < len(expected) else "<missing>"
            if a != b:
                print("  line %d" % i)
                print("    cpp   : %s" % a)
                print("    oracle: %s" % b)
    if cpp_side_text != ref_out:
        ok = False
        print("STDOUT SIDE MISMATCH")
        print("  cpp   : %r" % cpp_side_text)
        print("  oracle: %r" % ref_out)
    if proc.stderr != ref_err:
        ok = False
        print("STDERR SIDE MISMATCH")
        print("  cpp   : %r" % proc.stderr)
        print("  oracle: %r" % ref_err)

    if not keep and out_dir is None:
        shutil.rmtree(work, ignore_errors=True)
    if ok:
        extra = ""
        if profile_line:
            parts = profile_line.split()
            vals = dict(p.split("=", 1) for p in parts[1:])
            extra = " checked=%s active=%s ops=%s" % (
                vals.get("checked"), vals.get("active"), vals.get("ops"))
        print("PASS %s groups=%d avg=%.2f max=%d cut=%d cycles=%d%s"
              % (ir_path, model.stats["n_groups"], model.stats["avg_ops"],
                 model.stats["max_ops"], model.stats["cut_edges"], cycles,
                 extra))
    return ok, model.stats


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--ir", required=True)
    p.add_argument("--max-supernode", type=int, default=35)
    p.add_argument("--cycles", type=int, default=40)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--out")
    p.add_argument("--golden")
    p.add_argument("--keep", action="store_true")
    p.add_argument("--hold", type=int, default=0)
    p.add_argument("--profile", action="store_true")
    args = p.parse_args(argv)
    ok, _ = run(args.ir, args.max_supernode, args.cycles, args.seed,
                out_dir=args.out, golden=args.golden, keep=args.keep,
                hold=args.hold, profile=args.profile)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
