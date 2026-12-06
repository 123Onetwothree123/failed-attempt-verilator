#!/usr/bin/env python3
"""P14b: retrain clang PGO on one existing codegen model.

Mirrors the release build's clang-pgo path (no LTO, -march), but takes the
bench.lock + memguard 6 for the training run instead of the build lock.
"""

import argparse
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import p14_build  # noqa: E402

LOCK = "/home/abc/gsim-probe/bench.lock"
MEMGUARD = "/home/abc/gsim-probe/memguard.sh"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--cycles", type=int, default=200000)
    ap.add_argument("--cpu", default="23")
    ap.add_argument("--march", default="x86-64-v3")
    ap.add_argument("--cxx", default="clang++")
    ap.add_argument("--profdata", default="llvm-profdata")
    args = ap.parse_args()
    model = args.model.resolve()
    out = args.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    prof = out.parent / ("pgo-profile-" + out.name)
    if prof.exists():
        subprocess.run(["rm", "-rf", str(prof)], check=True)
    prof.mkdir(parents=True)
    base = ["-O3", "-std=c++17"]
    if args.march:
        base.append("-march=" + args.march)
    main = str(ROOT / "bench" / "npc_main.cpp")
    include = str(model)

    gen = out.parent / ("pgo-gen-" + out.name)
    steps = {}
    steps["gen"] = p14_build.run_step(
        [args.cxx] + base + ["-I", include, str(model / "model.cpp"), main,
         "-o", str(gen),
         "-fprofile-instr-generate=%s/npc.profraw" % prof],
        "pgo-gen", out.parent, 8)

    cmd = [MEMGUARD, "6", "--", "taskset", "-c", args.cpu, str(gen),
           args.image, str(args.cycles)]
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            t0 = time.monotonic()
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
            steps["train"] = {"wall_s": round(time.monotonic() - t0, 3),
                              "returncode": proc.returncode}
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    if not (prof / "npc.profraw").exists():
        raise SystemExit("PGO training produced no profraw")
    subprocess.run([args.profdata, "merge", "-o",
                    str(prof / "npc.profdata"), str(prof / "npc.profraw")],
                   check=True)
    steps["use"] = p14_build.run_step(
        [args.cxx] + base + ["-I", include, str(model / "model.cpp"), main,
         "-o", str(out),
         "-fprofile-instr-use=%s/npc.profdata" % prof],
        "pgo-use", out.parent, 8)
    sec = subprocess.run(["size", "-A", str(out)], capture_output=True,
                         text=True, check=True).stdout
    for line in sec.splitlines():
        f = line.split()
        if len(f) >= 2 and f[0] == ".text":
            steps["text"] = int(f[1])
    steps["binary"] = str(out)
    print(json.dumps(steps, indent=1))
    (out.parent / (out.name + ".pgo.json")).write_text(
        json.dumps(steps, indent=1) + "\n")


if __name__ == "__main__":
    main()
