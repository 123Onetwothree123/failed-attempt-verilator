#!/usr/bin/env python3
"""Alternating-order isolated A/B for two EIR model binaries (P14)."""

import argparse
import fcntl
import hashlib
import json
import statistics
import subprocess
import time
from pathlib import Path

GOLDEN = "0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e"
PREFIX = "1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274"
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


def run(binary, tag, outdir, cpu, cycles=None, image=IMAGE, golden=GOLDEN):
    uart = outdir / ("%s.uart" % tag)
    stamp = outdir / ("%s.time.json" % tag)
    cmd = [MEMGUARD, "6", "--", TIME, "-o", str(stamp), "--",
           "taskset", "-c", cpu, binary, image]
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
    want = PREFIX if cycles else golden
    ok = sha == want and (bool(cycles) or "HIT GOOD TRAP" in stdout + stderr)
    return {"tag": tag, "wall": wall, "user": user,
            "ratio": wall / user if user else 99.0, "ok": ok, "sha": sha,
            "maxrss_kb": info.get("memory"),
            "min_avail_gb": round(low, 2)}


def valid(b, c):
    return (b["ok"] and c["ok"] and b["ratio"] < 1.15 and c["ratio"] < 1.15)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--max-attempts", type=int, default=24)
    ap.add_argument("--cpu", default="23")
    ap.add_argument("--cycles", type=int, default=0)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--golden", default=GOLDEN)
    ap.add_argument("--single-order", action="store_true")
    ap.add_argument("--warmup", type=int, default=1)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    clean = []
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for _ in range(args.warmup):
                for name, binary in (("base", args.baseline),
                                     ("cand", args.candidate)):
                    run(binary, "warm-%s" % name, args.out, args.cpu,
                        args.cycles, args.image, args.golden)
            attempts = 0
            while len(clean) < args.rounds and attempts < args.max_attempts:
                r = len(clean)
                seq = [("base", args.baseline), ("cand", args.candidate)]
                if not args.single_order:
                    seq = seq + list(reversed(seq))
                elif r % 2:
                    seq.reverse()
                rec = []
                for index, (name, binary) in enumerate(seq):
                    rec.append((name, run(
                        binary, "r%d-%s-a%d" % (r, name, attempts),
                        args.out, args.cpu, args.cycles, args.image,
                        args.golden)))
                attempts += 1
                runs = [x[1] for x in rec]
                b = [x for x in runs if x["tag"].split("-")[1] == "base"]
                c = [x for x in runs if x["tag"].split("-")[1] == "cand"]
                ok = all(valid(x, y) for x, y in zip(b, c)) and \
                    all(x["ratio"] < 1.15 for x in runs)
                bw = sum(x["wall"] for x in b) / len(b)
                cw = sum(x["wall"] for x in c) / len(c)
                print("attempt %d base %.4f cand %.4f speedup %.4f %s"
                      % (attempts, bw, cw, bw / cw,
                         "KEEP" if ok else "DROP"))
                if ok:
                    clean.append({"baseline_wall": bw,
                                  "candidate_wall": cw,
                                  "speedup": bw / cw,
                                  "runs": runs})
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    speeds = [x["speedup"] for x in clean]
    allruns = [run for x in clean for run in x["runs"]]
    res = {
        "rounds": clean,
        "baseline_median": statistics.median(
            [x["baseline_wall"] for x in clean]) if clean else None,
        "candidate_median": statistics.median(
            [x["candidate_wall"] for x in clean]) if clean else None,
        "speedup_median": statistics.median(speeds) if speeds else None,
        "speedup_min": min(speeds) if speeds else None,
        "speedup_max": max(speeds) if speeds else None,
        "all_ok": all(x["ok"] for x in allruns) if allruns else False,
        "isolated": len(clean) == args.rounds,
        "attempts": attempts,
        "maxrss_kb": max((x["maxrss_kb"] or 0 for x in allruns),
                         default=None),
        "min_avail_gb": min((x["min_avail_gb"] for x in allruns),
                            default=None),
        "wall_user_max": max((x["ratio"] for x in allruns), default=None),
    }
    with open(args.out / "ab.json", "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: res[k] for k in (
        "baseline_median", "candidate_median", "speedup_median",
        "speedup_min", "speedup_max", "all_ok", "isolated", "attempts",
        "wall_user_max", "maxrss_kb", "min_avail_gb")}, indent=1))


if __name__ == "__main__":
    main()
