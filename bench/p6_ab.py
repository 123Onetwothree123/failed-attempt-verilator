#!/usr/bin/env python3
"""P6 interleaved isolated A/B.

Holds /home/abc/gsim-probe/bench.lock for the whole trial (stronger than a
per-run flock) and pins every run to --cpu. Any run with wall/CPU >= 1.15 is
retried up to --attempts; the trial fails if it cannot get clean runs.
Prototype runs are checked against the full-image UART golden hash.
"""

import argparse
import fcntl
import hashlib
import json
import os
import resource
import signal
import statistics
import sys
import time
from pathlib import Path

GOLDEN = ("0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d150620"
          "7b76e5e")
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")
LOCK = "/home/abc/gsim-probe/bench.lock"


def run_one(binary, image, tag, outdir, cpu, timeout, check_uart):
    outdir.mkdir(parents=True, exist_ok=True)
    uart = outdir / ("%s.uart" % tag)
    stdout = outdir / ("%s.stdout" % tag)
    stderr = outdir / ("%s.stderr" % tag)
    cmd = ["taskset", "-c", str(cpu), str(binary), str(image)]
    if check_uart:
        cmd += ["--uart-out", str(uart)]
    t0 = time.monotonic()
    pid = os.fork()
    if pid == 0:
        os.setsid()
        fo = os.open(stdout, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        fe = os.open(stderr, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        os.dup2(fo, 1)
        os.dup2(fe, 2)
        try:
            os.execvp("timeout", ["timeout", str(int(timeout)), *cmd])
        except OSError:
            os._exit(127)
    start = resource.getrusage(resource.RUSAGE_CHILDREN)
    _, status, ru = os.wait4(pid, 0)
    wall = time.monotonic() - t0
    cpu_s = ru.ru_utime + ru.ru_stime
    rc = os.waitstatus_to_exitcode(status)
    data = uart.read_bytes() if check_uart and uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest() if check_uart else None
    text = ""
    try:
        text = stdout.read_text(errors="replace") + \
            stderr.read_text(errors="replace")
    except OSError:
        pass
    ok = rc == 0
    if check_uart:
        ok = ok and sha == GOLDEN and "HIT GOOD TRAP" in text
    return {"tag": tag, "binary": str(binary), "wall_s": wall,
            "cpu_s": cpu_s, "ratio": wall / cpu_s if cpu_s else 99.0,
            "rss_kib": ru.ru_maxrss, "rc": rc, "sha256": sha, "ok": ok}


def run_clean(binary, image, tag, outdir, cpu, timeout, check_uart, attempts,
              contention):
    last = None
    for attempt in range(attempts):
        rec = run_one(binary, image, "%s-a%d" % (tag, attempt), outdir, cpu,
                      timeout, check_uart)
        rec["attempt"] = attempt
        if rec["ok"] and rec["ratio"] < contention:
            return rec
        last = rec
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--candidate", type=Path, required=True)
    ap.add_argument("--verilator", type=Path, default=None)
    ap.add_argument("--gsim", type=Path, default=None)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--cpu", default="9")
    ap.add_argument("--image", type=Path, default=Path(IMAGE))
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--contention-ratio", type=float, default=1.15)
    ap.add_argument("--golden-file", type=Path, default=None,
                    help="expected UART bytes; default is the primary golden")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    global GOLDEN
    if args.golden_file:
        GOLDEN = hashlib.sha256(args.golden_file.read_bytes()).hexdigest()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    refs = []
    if args.verilator:
        refs.append(("verilator", args.verilator, False))
    if args.gsim:
        refs.append(("gsim", args.gsim, False))
    contestants = [("baseline", args.baseline, True),
                   ("candidate", args.candidate, True)]

    lock = open(LOCK, "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    rounds = []
    try:
        for r in range(args.rounds):
            row = {"round": r}
            for name, binary, uart in refs + contestants:
                row[name] = run_clean(
                    binary, args.image, "r%d-%s" % (r, name), out,
                    args.cpu, args.timeout, uart, args.attempts,
                    args.contention_ratio)
                print("round %d %-9s %8.3f s cpu %8.3f ratio %.3f ok %s"
                      % (r, name, row[name]["wall_s"], row[name]["cpu_s"],
                         row[name]["ratio"], row[name]["ok"]), flush=True)
            rounds.append(row)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()

    result = {"rounds": rounds, "cpu": args.cpu,
              "image": str(args.image)}
    for name, _, _ in refs + contestants:
        walls = [x[name]["wall_s"] for x in rounds]
        result[name] = {
            "median_s": statistics.median(walls), "min_s": min(walls),
            "max_s": max(walls),
            "rss_kib": max(x[name]["rss_kib"] for x in rounds),
            "all_ok": all(x[name]["ok"] for x in rounds),
            "isolated": all(x[name]["ratio"] < args.contention_ratio
                            for x in rounds),
        }
    bw = result["baseline"]["median_s"]
    cw = result["candidate"]["median_s"]
    result["speedup_median"] = statistics.median(
        [x["baseline"]["wall_s"] / x["candidate"]["wall_s"] for x in rounds])
    result["gain_pct"] = (bw - cw) / bw * 100.0
    if args.verilator:
        result["vs_verilator"] = (result["verilator"]["median_s"] / cw)
    if args.gsim:
        result["vs_gsim"] = result["gsim"]["median_s"] / cw
    result["status"] = "PASS" if all(
        result[n]["all_ok"] and result[n]["isolated"]
        for n, _, _ in refs + contestants) else "FAIL"
    (out / "ab.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items() if k != "rounds"},
                     indent=1))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
