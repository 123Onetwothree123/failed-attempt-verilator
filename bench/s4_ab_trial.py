#!/usr/bin/env python3
"""Interleaved isolated A/B with one lock held for the whole trial."""

import argparse
import fcntl
import hashlib
import json
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

GOLDEN = ("0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d150620"
          "7b76e5e")
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
LOCK = "/home/abc/gsim-probe/bench.lock"


def run(binary, args, tag, outdir):
    uart = outdir / ("%s.uart" % tag)
    cmd = ["taskset", "-c", str(args.cpu), str(binary), args.image,
           "--uart-out", str(uart)]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=args.timeout)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = (after.ru_utime - before.ru_utime) + \
           (after.ru_stime - before.ru_stime)
    data = uart.read_bytes() if uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest()
    ok = (proc.returncode == 0 and sha == GOLDEN and
          "HIT GOOD TRAP" in proc.stdout + proc.stderr)
    return {"tag": tag, "wall": wall, "cpu": user, "ratio": wall / user
            if user else 99.0, "ok": ok, "sha": sha}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, type=Path)
    ap.add_argument("--candidate", required=True, type=Path)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--cpu", default="6")
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--golden-uart", type=Path, default=None)
    ap.add_argument("--contention-ratio", type=float, default=1.15)
    args = ap.parse_args()
    global GOLDEN
    if args.golden_uart is not None:
        GOLDEN = hashlib.sha256(args.golden_uart.read_bytes()).hexdigest()
    args.out.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK, "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        rounds = []
        for r in range(args.rounds):
            b = run(args.baseline, args, "r%d-base" % r, args.out)
            c = run(args.candidate, args, "r%d-cand" % r, args.out)
            rounds.append({"round": r, "baseline": b, "candidate": c})
            print("round %d base %.3f (%.2f) cand %.3f (%.2f) speedup %.3f"
                  % (r, b["wall"], b["ratio"], c["wall"], c["ratio"],
                     b["wall"] / c["wall"]))
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    bw = [x["baseline"]["wall"] for x in rounds]
    cw = [x["candidate"]["wall"] for x in rounds]
    result = {
        "rounds": rounds,
        "baseline_median": statistics.median(bw),
        "candidate_median": statistics.median(cw),
        "speedup_median": statistics.median(
            [x["baseline"]["wall"] / x["candidate"]["wall"] for x in rounds]),
        "baseline_minmax": [min(bw), max(bw)],
        "candidate_minmax": [min(cw), max(cw)],
        "all_ok": all(x["baseline"]["ok"] and x["candidate"]["ok"]
                      for x in rounds),
        "isolated": all(x["baseline"]["ratio"] < args.contention_ratio and
                        x["candidate"]["ratio"] < args.contention_ratio
                        for x in rounds),
    }
    with open(args.out / "ab.json", "w") as f:
        json.dump(result, f, indent=1)
    print(json.dumps({k: v for k, v in result.items() if k != "rounds"},
                     indent=1))
    return 0 if result["all_ok"] and result["isolated"] else 1


if __name__ == "__main__":
    sys.exit(main())
