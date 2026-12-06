#!/usr/bin/env python3
"""P14b: 200k-prefix screen of many codegen points against g192/4/maskor.

One bench.lock for the whole screen, interleaved base/cand/cand/base rounds.
Checks every candidate against the prefix UART golden.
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


def available_gb():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024 / 1024
    return 0.0


def run(binary, tag, outdir, cpu, cycles, image=IMAGE):
    uart = outdir / ("%s.uart" % tag)
    stamp = outdir / ("%s.time.json" % tag)
    cmd = [MEMGUARD, "6", "--", TIME, "-o", str(stamp), "--",
           "taskset", "-c", cpu, str(binary), image]
    if cycles:
        cmd.append(str(cycles))
    cmd.extend(["--uart-out", str(uart)])
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    low = available_gb()
    while proc.poll() is None:
        low = min(low, available_gb())
        time.sleep(0.05)
    stdout, stderr = proc.communicate()
    wall = time.monotonic() - t0
    info = json.loads(stamp.read_text()) if stamp.exists() else {}
    user = info.get("user", 0.0) + info.get("system", 0.0)
    data = uart.read_bytes() if uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest()
    want = PREFIX if cycles else GOLDEN
    ok = sha == want and (bool(cycles) or "HIT GOOD TRAP" in stdout + stderr)
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0, "ok": ok, "sha": sha,
            "maxrss_kb": info.get("memory"),
            "min_avail_gb": round(low, 2)}


def valid(r):
    return r["ok"] and r["ratio"] < 1.15


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, type=Path)
    ap.add_argument("--candidates", required=True, type=Path,
                    help="build.json from p14b_build.py")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--max-attempts", type=int, default=12)
    ap.add_argument("--cpu", default="23")
    ap.add_argument("--cycles", type=int, default=200000)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    points = json.load(open(args.candidates))["points"]
    cands = []
    seen = set()
    for p in points:
        key = (p["cap_ops"], p["chunk"], p["activation"])
        if key in seen or Path(p["binary"]) == args.base:
            continue
        seen.add(key)
        cands.append(p)

    results = {}
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            run(args.base, "warm-base", args.out, args.cpu, args.cycles,
                args.image)
            for p in cands:
                tag = "warm-g%d-c%d-%s" % (p["cap_ops"], p["chunk"],
                                           p["activation"])
                run(p["binary"], tag, args.out, args.cpu, args.cycles,
                    args.image)
            for p in cands:
                key = "g%d-c%d-%s" % (p["cap_ops"], p["chunk"],
                                      p["activation"])
                clean = []
                attempts = 0
                while len(clean) < args.rounds and attempts < args.max_attempts:
                    rec = []
                    for i, (name, binary) in enumerate((
                            ("base", args.base), ("cand", p["binary"]),
                            ("cand", p["binary"]), ("base", args.base))):
                        rec.append((name, run(
                            binary, "%s-r%d-%s-a%d" % (key, len(clean),
                                                       name, attempts),
                            args.out, args.cpu, args.cycles, args.image)))
                    attempts += 1
                    runs = [x[1] for x in rec]
                    if not all(valid(x) for x in runs):
                        continue
                    bw = sum(x["wall"] for n, x in rec if n == "base") / 2
                    cw = sum(x["wall"] for n, x in rec if n == "cand") / 2
                    clean.append({"base": bw, "cand": cw,
                                  "speedup": bw / cw, "runs": runs})
                    print("%s round %d base %.4f cand %.4f speedup %.4f"
                          % (key, len(clean), bw, cw, bw / cw), flush=True)
                if not clean:
                    results[key] = {"error": "no clean round"}
                    continue
                speeds = [x["speedup"] for x in clean]
                results[key] = {
                    "cap_ops": p["cap_ops"], "chunk": p["chunk"],
                    "activation": p["activation"],
                    "text": p.get("text"),
                    "base_median": statistics.median(
                        x["base"] for x in clean),
                    "cand_median": statistics.median(
                        x["cand"] for x in clean),
                    "speedup_median": statistics.median(speeds),
                    "speedup_min": min(speeds),
                    "speedup_max": max(speeds),
                    "all_ok": all(x["ok"] for c in clean for x in c["runs"]),
                    "rounds": clean,
                }
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

    with open(args.out / "screen.json", "w") as f:
        json.dump({"base": str(args.base), "cycles": args.cycles,
                   "results": results}, f, indent=1)
    ranked = sorted(results.items(),
                    key=lambda kv: kv[1].get("speedup_median", 0),
                    reverse=True)
    print(json.dumps({k: {kk: vv for kk, vv in v.items()
                          if kk != "rounds"} for k, v in ranked}, indent=1))


if __name__ == "__main__":
    main()
