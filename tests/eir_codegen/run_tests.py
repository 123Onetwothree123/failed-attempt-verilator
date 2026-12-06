#!/usr/bin/env python3
"""Fixture tests for gen.eir.codegen: compile and compare against eir_ref."""

import argparse
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from eir_ref import EirRef, run_trace, run_trace_streams  # noqa: E402

LOCK = "/home/abc/gsim-probe/build.lock"


def make_rows(obj, cycles, seed):
    by_name = {v["name"]: v for v in obj["vars"]}
    names = [v["name"] for v in obj["vars"] if v["kind"] == "input"]
    rng = random.Random(seed)
    rows = []
    for c in range(cycles):
        row = {}
        for name in names:
            width = by_name[name]["width"]
            if name == "clock":
                row[name] = c & 1
            elif name == "reset":
                row[name] = 1 if c in (0, cycles // 2) else 0
            elif name in ("addr", "raddr"):
                row[name] = rng.randrange(0, min(16, 1 << width))
            elif name in ("we", "uart_rx_valid"):
                row[name] = 1 if (c % 3 == 0) else 0
            else:
                row[name] = rng.randrange(0, 1 << min(width, 8))
        rows.append(row)
    return names, rows


def write_trace(path, names, rows):
    with open(path, "w") as f:
        f.write("cycle " + " ".join(names) + "\n")
        for row in rows:
            f.write(" ".join(str(row[n]) for n in names) + "\n")


def compile_run(model_dir, trace_path, compare, work_dir):
    exe = os.path.join(work_dir, "trace")
    cmd = ["flock", "-w", "300", LOCK, "g++", "-O3", "-std=c++17",
           "-I", model_dir, os.path.join(model_dir, "model.cpp"),
           os.path.join(HERE, "trace_main.cpp"), "-o", exe]
    subprocess.run(cmd, check=True)
    run = subprocess.run([exe, trace_path] + compare, check=False,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=300)
    return run


def test_fixture(path, cycles=40, seed=1, cap=4, inline=True, groups="auto",
                 dirty_regs=False, cse_max_ops=8, activation="maskor",
                 dispatch="chain", lazy_pre=False, commit_changed=False):
    with open(path) as f:
        obj = json.load(f)
    work = tempfile.mkdtemp(prefix="eir_codegen_", dir="/tmp/opencode")
    try:
        model_dir = os.path.join(work, "model")
        cmd = [sys.executable, "-m", "gen.eir.codegen", "--eir", path,
               "--groups", groups, "--cap", str(cap), "--out", model_dir,
               "--profile"]
        if not inline:
            cmd.append("--no-inline")
        if dirty_regs:
            cmd.append("--dirty-regs")
        cmd.extend(["--cse-max-ops", str(cse_max_ops),
                    "--activation", activation, "--dispatch", dispatch])
        if lazy_pre:
            cmd.append("--lazy-pre")
        if commit_changed:
            cmd.append("--commit-changed")
        gen = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        if gen.returncode != 0:
            return False, "codegen failed:\n" + gen.stderr + gen.stdout

        names, rows = make_rows(obj, cycles, seed)
        trace_path = os.path.join(work, "trace.txt")
        write_trace(trace_path, names, rows)
        compare = [v["name"] for v in obj["vars"]
                   if v["kind"] in ("output", "reg")]
        expected_lines, expected_out, expected_err, _m = \
            run_trace_streams(obj, rows, compare)
        run = compile_run(model_dir, trace_path, compare, work)
        if run.returncode != 0:
            return False, "run failed rc=%d\n%s" % (
                run.returncode, run.stderr.decode("utf-8", "replace")[-4000:])
        got_out = run.stdout.decode("utf-8", "replace")
        if got_out != expected_out:
            return False, "stdout mismatch\n got: %r\n exp: %r" % (
                got_out[-2000:], expected_out[-2000:])
        got_err = run.stderr.decode("utf-8", "replace")
        if got_err != expected_err:
            return False, "stderr mismatch\n got: %r\n exp: %r" % (
                got_err[-2000:], expected_err[-2000:])
        return True, "cycles=%d" % cycles
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--eir", action="append")
    p.add_argument("--cycles", type=int, default=40)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--cap", type=int, default=4)
    p.add_argument("--no-inline", action="store_true")
    p.add_argument("--groups", default="auto")
    p.add_argument("--e1-fixtures", action="store_true")
    p.add_argument("--dirty-regs", action="store_true")
    p.add_argument("--cse-max-ops", type=int, default=8)
    p.add_argument("--activation", default="maskor")
    p.add_argument("--dispatch", default="chain")
    p.add_argument("--lazy-pre", action="store_true")
    p.add_argument("--commit-changed", action="store_true")
    a = p.parse_args(argv)
    paths = list(a.eir) if a.eir else sorted(glob.glob(os.path.join(
        HERE, "fixtures", "*.eir.json")))
    e1 = "/home/abc/gsim-sv-proto-s2e1/out/eir/fixtures"
    if a.e1_fixtures and os.path.isdir(e1):
        paths.extend(sorted(glob.glob(os.path.join(e1, "*.eir.json"))))
    failures = 0
    for path in paths:
        ok, detail = test_fixture(path, cycles=a.cycles, seed=a.seed,
                                  cap=a.cap, inline=not a.no_inline,
                                  groups=a.groups, dirty_regs=a.dirty_regs,
                                  cse_max_ops=a.cse_max_ops,
                                  activation=a.activation,
                                  dispatch=a.dispatch, lazy_pre=a.lazy_pre,
                                  commit_changed=a.commit_changed)
        print("%s %s: %s" % ("PASS" if ok else "FAIL",
                             os.path.basename(path), detail))
        if not ok:
            failures += 1
    print("RESULT %s failures=%d fixtures=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, len(paths)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
