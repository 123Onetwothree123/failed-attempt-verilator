#!/usr/bin/env python3
"""P14b: clean paired prefix screen without the in-process memory poll.

bench/p14_ab.py polls /proc/meminfo while the child runs, which perturbs a
0.5 s prefix run.  memguard already gates on free memory, so here we just
block on subprocess.run.  One bench.lock for the whole screen.
"""

import argparse
import fcntl
import hashlib
import json
import statistics
import subprocess
import time
from pathlib import Path

PREFIX = "1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274"
GOLDEN = "0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
LOCK = "/home/abc/gsim-probe/bench.lock"
MEMGUARD = "/home/abc/gsim-probe/memguard.sh"
TIME = "/home/abc/.local/bin/time"


def run(binary, tag, outdir, cpu, cycles, image, want):
    uart = outdir / ("%s.uart" % tag)
    stamp = outdir / ("%s.time.json" % tag)
    cmd = [MEMGUARD, "6", "--", TIME, "-o", str(stamp), "--",
           "taskset", "-c", cpu, str(binary), image]
    if cycles:
        cmd.append(str(cycles))
    cmd.extend(["--uart-out", str(uart)])
    t0 = time.monotonic()
    subprocess.run(cmd, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    wall = time.monotonic() - t0
    info = json.loads(stamp.read_text()) if stamp.exists() else {}
    user = info.get("user", 0.0) + info.get("system", 0.0)
    sha = hashlib.sha256(uart.read_bytes()).hexdigest() if uart.exists() else ""
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0,
            "ok": sha == want and wall / user < 1.12 if user else False,
            "sha": sha}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, type=Path)
    ap.add_argument("--candidates", required=True, type=Path)
    ap.add_argument("--activation", default="maskor")
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--cpu", default="23")
    ap.add_argument("--cycles", type=int, default=200000)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    cycles = 0 if args.full else args.cycles
    want = GOLDEN if args.full else PREFIX
    points = json.load(open(args.candidates))["points"]
    base = args.base.resolve()
    cands = [p for p in points if p["activation"] == args.activation
             and Path(p["binary"]).resolve() != base]
    results = {}
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for p in [None] + cands:
                b = base if p is None else Path(p["binary"])
                run(b, "warm-" + (p and "cand" or "base"), args.out,
                    args.cpu, cycles, args.image, want)
            for p in cands:
                key = "g%d-c%d-%s" % (p["cap_ops"], p["chunk"],
                                      p["activation"])
                clean = []
                for r in range(args.rounds):
                    seq = [("base", base), ("cand", p["binary"]),
                           ("cand", p["binary"]), ("base", base)]
                    if r % 2:
                        seq = list(reversed(seq))
                    rec = [(n, run(b, "%s-r%d-%s" % (key, r, n), args.out,
                                   args.cpu, cycles, args.image, want))
                           for n, b in seq]
                    if not all(x[1]["ok"] for x in rec):
                        print("%s r%d DROP %s" % (
                            key, r, [x[1]["ratio"] for x in rec]),
                            flush=True)
                        continue
                    bw = sum(x["wall"] for n, x in rec if n == "base") / 2
                    cw = sum(x["wall"] for n, x in rec if n == "cand") / 2
                    bu = sum(x["user"] for n, x in rec if n == "base") / 2
                    cu = sum(x["user"] for n, x in rec if n == "cand") / 2
                    clean.append({"base": bw, "cand": cw,
                                  "wall_speedup": bw / cw,
                                  "user_speedup": bu / cu,
                                  "runs": [x for _, x in rec]})
                    print("%s r%d wall %.4f/%.4f %.4f  user %.4f/%.4f %.4f"
                          % (key, r, bw, cw, bw / cw, bu, cu, bu / cu),
                          flush=True)
                if not clean:
                    results[key] = {"error": "no clean round"}
                    continue
                results[key] = {
                    "cap_ops": p["cap_ops"], "chunk": p["chunk"],
                    "activation": p["activation"], "text": p.get("text"),
                    "base_median": statistics.median(
                        x["base"] for x in clean),
                    "cand_median": statistics.median(
                        x["cand"] for x in clean),
                    "wall_speedup_median": statistics.median(
                        x["wall_speedup"] for x in clean),
                    "user_speedup_median": statistics.median(
                        x["user_speedup"] for x in clean),
                    "wall_speedup_min": min(x["wall_speedup"]
                                            for x in clean),
                    "wall_speedup_max": max(x["wall_speedup"]
                                            for x in clean),
                    "rounds": clean,
                }
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    with open(args.out / "pair.json", "w") as f:
        json.dump({"base": str(args.base), "cycles": args.cycles,
                   "results": results}, f, indent=1)
    ranked = sorted(results.items(),
                    key=lambda kv: kv[1].get("wall_speedup_median", 0),
                    reverse=True)
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "rounds"}
                      for k, v in ranked}, indent=1))


if __name__ == "__main__":
    main()
