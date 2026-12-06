#!/usr/bin/env python3
"""Build MT EIR models for several thread counts and compilers."""

import argparse
import fcntl
import hashlib
import json
import os
import resource
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
LOCK = "/home/abc/gsim-probe/build.lock"
T1_SHA = "da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd):
    start = time.perf_counter()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(cmd, cwd=cwd, check=True)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "wall_s": time.perf_counter() - start,
        "user_s": after.ru_utime - before.ru_utime,
        "sys_s": after.ru_stime - before.ru_stime,
    }


def text_bytes(path):
    out = subprocess.check_output(["size", path], text=True)
    for line in out.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 2 and fields[-1] == path:
            return int(fields[0])
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", nargs="+", type=int,
                    default=[1, 2, 4, 8])
    ap.add_argument("--compilers", nargs="+", default=["clang", "gcc"])
    ap.add_argument("--absorb", choices=("defer", "poll"), default="poll")
    ap.add_argument("--partition", default="auto")
    ap.add_argument("--groups", default="out/eir/npc.groups.g192.json")
    ap.add_argument("--eir", default="out/eir/npc.eir.json")
    ap.add_argument("--cap", type=int, default=192)
    ap.add_argument("--out", default="out/mt")
    ap.add_argument("--cores", default="3,4,5")
    args = ap.parse_args(argv)

    cc = {"clang": "clang++", "gcc": "g++"}
    for name in args.compilers:
        if name not in cc:
            raise SystemExit("unknown compiler %s" % name)

    out_root = os.path.join(ROOT, args.out)
    os.makedirs(out_root, exist_ok=True)
    lock_fd = os.open(LOCK, os.O_RDONLY)
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    summary = {"absorb": args.absorb, "partition": args.partition,
               "models": {}, "binaries": {}}
    try:
        for t in args.threads:
            model_dir = os.path.join(out_root, "model_t%d" % t)
            cmd = ["python3", "-m", "gen.eir.codegen",
                   "--eir", args.eir, "--groups", args.groups,
                   "--cap", str(args.cap), "--activation", "maskor",
                   "--dirty-regs", "--lazy-pre", "--commit-changed",
                   "--threads", str(t),
                   "--mt-absorb", args.absorb,
                   "--partition", args.partition, "--out", model_dir]
            stat = run(["taskset", "-c", args.cores] + cmd, ROOT)
            src = os.path.join(model_dir, "model.cpp")
            hdr = os.path.join(model_dir, "model.h")
            entry = {"codegen": stat, "model_cpp_sha256": sha256(src),
                     "model_h_sha256": sha256(hdr),
                     "model_cpp_bytes": os.path.getsize(src),
                     "model_h_bytes": os.path.getsize(hdr)}
            if t == 1 and entry["model_cpp_sha256"] != T1_SHA:
                raise SystemExit("T=1 model.cpp sha mismatch: %s"
                                 % entry["model_cpp_sha256"])
            summary["models"][str(t)] = entry
            for name in args.compilers:
                binary = os.path.join(out_root, "npc_t%d_%s" % (t, name))
                cmd = [cc[name], "-O3", "-std=c++17", "-pthread", "-latomic",
                       "-I", model_dir, src,
                       os.path.join(ROOT, "bench", "npc_main.cpp"),
                       "-o", binary]
                stat = run(["taskset", "-c", args.cores] + cmd, ROOT)
                summary["binaries"]["t%d_%s" % (t, name)] = {
                    "path": binary, "compile": stat,
                    "sha256": sha256(binary), "text_bytes": text_bytes(binary),
                    "bytes": os.path.getsize(binary)}
                print("built %s %.2fs text=%s" %
                      (binary, stat["wall_s"], text_bytes(binary)),
                      flush=True)
        with open(os.path.join(out_root, "build_mt.json"), "w") as f:
            json.dump(summary, f, indent=1, sort_keys=True)
            f.write("\n")
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
