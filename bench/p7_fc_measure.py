#!/usr/bin/env python3
"""Measure compile CPU and max RSS for the field-cache variants."""

import json
import os
import resource
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/"
       "microbench-riscv64gc-npc.bin")
BIN = {"default": "out/p7/g192/def"}
for v in ("ch256", "ch512", "w24", "w48", "w96", "w192",
          "w24l", "w48l", "w96l"):
    BIN[v] = "out/p7/fc/%s/model" % v


def child_usage(cmd):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return (after.ru_utime - before.ru_utime) + \
           (after.ru_stime - before.ru_stime), proc.returncode


def main():
    rows = []
    for name, d in BIN.items():
        model = ROOT / d
        exe = "/tmp/opencode/fc_%s_timed" % name
        cpu, rc = child_usage([
            "flock", "/home/abc/gsim-probe/build.lock",
            "taskset", "-c", "6", "clang++", "-O3", "-std=c++17",
            "-I", str(model), str(model / "model.cpp"),
            str(ROOT / "bench" / "npc_main.cpp"), "-o", exe])
        if rc != 0:
            rows.append({"name": name, "compile_cpu": cpu, "error": rc})
            continue
        uart = "/tmp/opencode/fc_%s.uart" % name
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        p = subprocess.Popen([
            "flock", "/home/abc/gsim-probe/bench.lock", "-c",
            "taskset -c 11 %s %s --uart-out %s" % (exe, IMG, uart)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _pid, status, ru = os.wait4(p.pid, 0)
        rows.append({
            "name": name,
            "compile_cpu": round(cpu, 2),
            "rss_kb": ru.ru_maxrss,
            "run_cpu": round(ru.ru_utime + ru.ru_stime, 2),
            "rc": os.waitstatus_to_exitcode(status),
        })
        print(json.dumps(rows[-1]))
    with open(ROOT / "out" / "p7" / "fc" / "measure.json", "w") as f:
        json.dump(rows, f, indent=1)


if __name__ == "__main__":
    main()
