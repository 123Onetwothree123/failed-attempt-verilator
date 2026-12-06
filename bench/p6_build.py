#!/usr/bin/env python3
"""Compile the generated NPC model, with optional PGO phases.

Builds always hold /home/abc/gsim-probe/build.lock and run on a P6 core.
Compile wall/CPU, .text bytes, binary size and the command are recorded as
JSON next to the output binary.
"""

import argparse
import hashlib
import json
import os
import resource
import shlex
import subprocess
import sys
import time
from pathlib import Path

BUILD_LOCK = "/home/abc/gsim-probe/build.lock"
IMAGE = ("/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/"
         "build/microbench-riscv64gc-npc.bin")


def text_bytes(binary):
    out = subprocess.run(["size", "-A", str(binary)], capture_output=True,
                         text=True, check=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == ".text":
            return int(parts[1])
    return None


def run_locked(cmd, cwd, timeout=1800):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = subprocess.run(
        ["flock", BUILD_LOCK, *cmd], cwd=cwd, capture_output=True,
        text=True, timeout=timeout)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = ((after.ru_utime - before.ru_utime) +
           (after.ru_stime - before.ru_stime))
    return {"cmd": " ".join(shlex.quote(x) for x in cmd), "wall_s": wall,
            "cpu_s": cpu, "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-8000:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--main", type=Path, required=True)
    ap.add_argument("--cxx", default="g++")
    ap.add_argument("--flags", default="-O3 -std=c++17")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--kind", choices=("plain", "gcc-pgo", "clang-pgo"),
                    default="plain")
    ap.add_argument("--profile-dir", type=Path, default=None)
    ap.add_argument("--train-cycles", type=int, default=200000)
    ap.add_argument("--cpu", default="10")
    ap.add_argument("--image", type=Path, default=Path(IMAGE))
    ap.add_argument("--workspace", type=Path,
                    default=Path(__file__).resolve().parent.parent)
    args = ap.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    flags = shlex.split(args.flags)
    base_cmd = [args.cxx, *flags, "-I", str(args.model),
                str(args.model / "model.cpp"), str(args.main), "-o",
                str(args.out)]
    doc = {"compiler": args.cxx, "flags": flags, "kind": args.kind,
           "model": str(args.model), "out": str(args.out), "steps": []}

    if args.kind == "plain":
        doc["steps"].append(run_locked(base_cmd, args.workspace))
    elif args.kind == "gcc-pgo":
        prof = args.profile_dir or (args.out.parent / "pgo-profile")
        if prof.exists():
            subprocess.run(["rm", "-rf", str(prof)], check=True)
        prof.mkdir(parents=True)
        gen = [*base_cmd[:-2], f"-fprofile-generate={prof}", "-o",
               str(args.out)]
        doc["steps"].append(run_locked(gen, args.workspace))
        train = ["taskset", "-c", args.cpu, str(args.out), str(args.image),
                 str(args.train_cycles)]
        doc["train"] = run_locked(train, args.workspace)
        use = [*base_cmd[:-2], f"-fprofile-use={prof}",
               "-fprofile-correction", "-o", str(args.out)]
        doc["steps"].append(run_locked(use, args.workspace))
        doc["profile_dir"] = str(prof)
    else:
        prof = args.profile_dir or (args.out.parent / "pgo-profdata")
        raw = prof.with_suffix(".profraw")
        gen = [*base_cmd[:-2], f"-fprofile-instr-generate={raw}", "-o",
               str(args.out)]
        doc["steps"].append(run_locked(gen, args.workspace))
        env = dict(os.environ, LLVM_PROFILE_FILE=str(raw))
        train = ["taskset", "-c", args.cpu, str(args.out), str(args.image),
                 str(args.train_cycles)]
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        t0 = time.monotonic()
        proc = subprocess.run(["flock", BUILD_LOCK, *train],
                              cwd=args.workspace, env=env,
                              capture_output=True, text=True, timeout=1800)
        wall = time.monotonic() - t0
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        doc["train"] = {
            "cmd": " ".join(train), "wall_s": wall,
            "cpu_s": ((after.ru_utime - before.ru_utime) +
                      (after.ru_stime - before.ru_stime)),
            "returncode": proc.returncode,
            "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-4000:]}
        prof.parent.mkdir(parents=True, exist_ok=True)
        doc["merge"] = run_locked(
            ["llvm-profdata", "merge", "-output", str(prof), str(raw)],
            args.workspace)
        use = [*base_cmd[:-2], f"-fprofile-instr-use={prof}", "-o",
               str(args.out)]
        doc["steps"].append(run_locked(use, args.workspace))
        doc["profile"] = str(prof)

    ok = (all(s["returncode"] == 0 for s in doc["steps"])
          and doc["out"] and Path(args.out).is_file())
    if args.kind != "plain" and ok:
        ok = bool(prof and prof.exists()) and (
            doc.get("train") is None or doc["train"]["returncode"] in (0, 1))
    if Path(args.out).is_file():
        doc["text_bytes"] = text_bytes(args.out)
        doc["binary_bytes"] = Path(args.out).stat().st_size
        doc["binary_sha256"] = hashlib.sha256(
            Path(args.out).read_bytes()).hexdigest()
    doc["status"] = "PASS" if ok else "FAIL"
    meta = Path(str(args.out) + ".build.json")
    meta.write_text(json.dumps(doc, indent=1))
    print(json.dumps({k: v for k, v in doc.items() if k != "steps"} |
                     {"step_walls": [s["wall_s"] for s in doc["steps"]],
                      "step_cpus": [s["cpu_s"] for s in doc["steps"]]},
                     indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
