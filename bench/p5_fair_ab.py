#!/usr/bin/env python3
"""P5 fair A/B: one prototype and several reference simulators, interleaved.

The prototype is checked against a golden UART byte stream.  Reference
simulators are only required to exit 0; Verilator/GSIM print their own
correctness status to stdout.  Holds the whole-trial bench lock and pins each
run to one core; a run with wall/CPU >= --contention-ratio is retried.
"""

import argparse
import fcntl
import hashlib
import json
import os
import resource
import statistics
import sys
import time
from pathlib import Path

LOCK = "/home/abc/gsim-probe/bench.lock"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")


def run_one(binary, image, tag, outdir, cpu, timeout, uart_out, check_uart):
    outdir.mkdir(parents=True, exist_ok=True)
    uart = outdir / ("%s.uart" % tag)
    stdout = outdir / ("%s.stdout" % tag)
    stderr = outdir / ("%s.stderr" % tag)
    cmd = ["taskset", "-c", str(cpu), str(binary), str(image)]
    if uart_out:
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
    _, status, ru = os.wait4(pid, 0)
    wall = time.monotonic() - t0
    cpu_s = ru.ru_utime + ru.ru_stime
    rc = os.waitstatus_to_exitcode(status)
    data = uart.read_bytes() if check_uart and uart.exists() else b""
    sha = hashlib.sha256(data).hexdigest() if check_uart else None
    text = ""
    try:
        text = (stdout.read_text(errors="replace")
                + stderr.read_text(errors="replace"))
    except OSError:
        pass
    ok = rc == 0
    if check_uart:
        ok = ok and sha == check_uart and "HIT GOOD TRAP" in text
    return {"tag": tag, "binary": str(binary), "wall_s": wall,
            "cpu_s": cpu_s, "ratio": wall / cpu_s if cpu_s else 99.0,
            "rss_kib": ru.ru_maxrss, "rc": rc, "sha256": sha, "ok": ok,
            "stdout_tail": text[-400:]}


def run_clean(binary, image, tag, outdir, cpu, timeout, uart_out, golden,
              attempts, contention):
    last = None
    for attempt in range(attempts):
        rec = run_one(binary, image, "%s-a%d" % (tag, attempt), outdir, cpu,
                      timeout, uart_out, golden)
        rec["attempt"] = attempt
        if rec["ok"] and rec["ratio"] < contention:
            return rec
        last = rec
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", action="append", default=[],
                    metavar="NAME=BINARY", required=True)
    ap.add_argument("--ref", action="append", default=[],
                    metavar="NAME=BINARY")
    ap.add_argument("--image", type=Path, default=Path(IMAGE))
    ap.add_argument("--golden-file", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--cpu", default="7")
    ap.add_argument("--timeout", type=float, default=600.0)
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--contention-ratio", type=float, default=1.15)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    golden = hashlib.sha256(args.golden_file.read_bytes()).hexdigest()
    def pairs(items, flag):
        out = []
        for item in items:
            name, sep, binary = item.partition("=")
            if not sep:
                raise SystemExit("bad %s %r" % (flag, item))
            out.append((name, Path(binary)))
        return out

    refs = pairs(args.ref, "--ref")
    cands = pairs(args.candidate, "--candidate")
    args.out.mkdir(parents=True, exist_ok=True)

    lock = open(LOCK, "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    rounds = []
    try:
        for r in range(args.rounds):
            row = {"round": r}
            for name, binary in refs:
                row[name] = run_clean(binary, args.image, "r%d-%s" % (r, name),
                                      args.out, args.cpu, args.timeout, False,
                                      None, args.attempts,
                                      args.contention_ratio)
                print("round %d %-16s %9.3f s cpu %8.3f ratio %.3f ok %s"
                      % (r, name, row[name]["wall_s"], row[name]["cpu_s"],
                         row[name]["ratio"], row[name]["ok"]), flush=True)
            for name, binary in cands:
                row[name] = run_clean(binary, args.image,
                                      "r%d-%s" % (r, name), args.out,
                                      args.cpu, args.timeout, True, golden,
                                      args.attempts, args.contention_ratio)
                print("round %d %-16s %9.3f s cpu %8.3f ratio %.3f ok %s"
                      % (r, name, row[name]["wall_s"], row[name]["cpu_s"],
                         row[name]["ratio"], row[name]["ok"]), flush=True)
            rounds.append(row)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()

    result = {"rounds": rounds, "cpu": args.cpu, "image": str(args.image),
              "golden_sha256": golden}
    names = [n for n, _ in refs] + [n for n, _ in cands]
    for name in names:
        walls = [x[name]["wall_s"] for x in rounds]
        result[name] = {
            "median_s": statistics.median(walls), "min_s": min(walls),
            "max_s": max(walls),
            "rss_kib": max(x[name]["rss_kib"] for x in rounds),
            "all_ok": all(x[name]["ok"] for x in rounds),
            "isolated": all(x[name]["ratio"] < args.contention_ratio
                            for x in rounds),
        }
    for cname, _ in cands:
        cw = result[cname]["median_s"]
        for name, _ in refs:
            result["%s_over_%s" % (name, cname)] = (
                result[name]["median_s"] / cw)
    result["status"] = "PASS" if all(
        result[n]["all_ok"] and result[n]["isolated"] for n in names) else "FAIL"
    (args.out / "ab.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: v for k, v in result.items() if k != "rounds"},
                     indent=1))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
