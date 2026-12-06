#!/usr/bin/env python3
"""Interleaved isolated A/B for two EIR model binaries (full NPC), P8."""

import argparse
import fcntl
import hashlib
import json
import resource
import statistics
import subprocess
import time
from pathlib import Path

GOLDEN = "0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e"
PREFIX = "1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
LOCK = "/home/abc/gsim-probe/bench.lock"


def run(binary, tag, outdir, cpu, cycles=None, image=IMAGE, golden=GOLDEN):
    uart = outdir / ("%s.uart" % tag)
    cmd = ["taskset", "-c", cpu, binary, image]
    if cycles:
        cmd.append(str(cycles))
    cmd.extend(["--uart-out", str(uart)])
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=900)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = (after.ru_utime - before.ru_utime) + \
           (after.ru_stime - before.ru_stime)
    data = uart.read_bytes() if uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest()
    want = PREFIX if cycles else golden
    ok = sha == want and (bool(cycles) or "HIT GOOD TRAP" in
                          proc.stdout + proc.stderr)
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0, "ok": ok, "sha": sha}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--max-attempts", type=int, default=12)
    ap.add_argument("--cpu", default="13")
    ap.add_argument("--cycles", type=int, default=0)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--golden", default=GOLDEN)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    clean = []
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            attempts = 0
            while len(clean) < args.rounds and attempts < args.max_attempts:
                r = len(clean)
                b = run(args.baseline, "r%d-base-a%d" % (r, attempts),
                        args.out, args.cpu, args.cycles, args.image,
                        args.golden)
                c = run(args.candidate, "r%d-cand-a%d" % (r, attempts),
                        args.out, args.cpu, args.cycles, args.image,
                        args.golden)
                attempts += 1
                ok = (b["ok"] and c["ok"] and b["ratio"] < 1.15 and
                      c["ratio"] < 1.15)
                print("attempt %d base %.4f (%.3f) cand %.4f (%.3f) "
                      "speedup %.4f %s"
                      % (attempts, b["wall"], b["ratio"], c["wall"],
                         c["ratio"], b["wall"] / c["wall"],
                         "KEEP" if ok else "DROP"))
                if ok:
                    clean.append({"baseline": b, "candidate": c})
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    bw = [x["baseline"]["wall"] for x in clean]
    cw = [x["candidate"]["wall"] for x in clean]
    res = {
        "rounds": clean,
        "baseline_median": statistics.median(bw) if bw else None,
        "candidate_median": statistics.median(cw) if cw else None,
        "speedup_median": statistics.median(
            [x["baseline"]["wall"] / x["candidate"]["wall"] for x in clean])
        if clean else None,
        "all_ok": all(x["baseline"]["ok"] and x["candidate"]["ok"]
                      for x in clean),
        "isolated": len(clean) == args.rounds,
        "attempts": attempts,
        "wall_user_max": max([x["baseline"]["ratio"] for x in clean] +
                             [x["candidate"]["ratio"] for x in clean])
        if clean else None,
    }
    with open(args.out / "ab.json", "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: res[k] for k in (
        "baseline_median", "candidate_median", "speedup_median",
        "all_ok", "isolated", "attempts", "wall_user_max")}, indent=1))


if __name__ == "__main__":
    main()
