#!/usr/bin/env python3
"""Interleaved isolated screen of many candidates against one baseline (P11).

Holds bench.lock for the whole screen, pins every run to --cpu, retries any
run with wall/user >= 1.15, and verifies the full-image UART golden.  Used for
cheap BOLT/linker variant screens before a 5-round confirmation.
"""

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


def run(binary, tag, outdir, cpu, cycles, image, golden):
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
    want = golden
    ok = sha == want and (bool(cycles) or "HIT GOOD TRAP" in
                          proc.stdout + proc.stderr)
    return {"wall": wall, "user": user,
            "ratio": wall / user if user else 99.0, "ok": ok, "sha": sha}


def clean_run(binary, tag, outdir, cpu, cycles, image, golden, attempts):
    for a in range(attempts):
        rec = run(binary, "%s-a%d" % (tag, a), outdir, cpu, cycles, image,
                  golden)
        if rec["ok"] and rec["ratio"] < 1.15:
            return rec
    rec["failed"] = True
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", action="append", default=[],
                    help="name=path")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--attempts", type=int, default=6)
    ap.add_argument("--cpu", default="19")
    ap.add_argument("--cycles", type=int, default=0)
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--golden", default=GOLDEN)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    if args.cycles and args.golden == GOLDEN:
        args.golden = PREFIX
    cands = []
    for spec in args.candidate:
        name, _, path = spec.partition("=")
        cands.append((name, path))
    args.out.mkdir(parents=True, exist_ok=True)

    rows = {name: [] for name, _ in cands}
    bases = []
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            for r in range(args.rounds):
                b = clean_run(args.baseline, "r%d-base" % r, args.out,
                              args.cpu, args.cycles, args.image, args.golden,
                              args.attempts)
                bases.append(b)
                order = cands if r % 2 == 0 else list(reversed(cands))
                for name, path in order:
                    c = clean_run(path, "r%d-%s" % (r, name), args.out,
                                  args.cpu, args.cycles, args.image,
                                  args.golden, args.attempts)
                    rows[name].append(c)
                    print("r%d %-12s base %.4f cand %.4f speedup %.4f %s"
                          % (r, name, b["wall"], c["wall"],
                             b["wall"] / c["wall"],
                             "ok" if not c.get("failed") else "FAIL"),
                          flush=True)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

    res = {"baseline": bases, "candidates": rows,
           "baseline_median": statistics.median([x["wall"] for x in bases])}
    for name, recs in rows.items():
        walls = [x["wall"] for x in recs]
        res[name] = {
            "median": statistics.median(walls),
            "speedup_median": statistics.median(
                [b["wall"] / c["wall"] for b, c in zip(bases, recs)]),
            "all_ok": all(x["ok"] and not x.get("failed") for x in recs),
            "sha": recs[0]["sha"],
        }
    (args.out / "screen.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in res if k not in
                      ("baseline", "candidates")}, indent=1))


if __name__ == "__main__":
    main()
