#!/usr/bin/env python3
"""Build a G2 C++ model into a trace-driven executable for run_diff.py."""

import argparse
import os
import subprocess
import sys

DEFAULT_PKG = "/home/abc/gsim-sv-proto-g2"
TRACE_MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "trace_main.cpp")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--compare", default="")
    parser.add_argument("--pkg",
                        default=os.environ.get("G4_G2_PKG", DEFAULT_PKG))
    parser.add_argument("--cap", type=int,
                        default=int(os.environ.get("G4_G2_CAP", "35")))
    args = parser.parse_args(argv[1:])

    os.makedirs(args.out, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = args.pkg + os.pathsep + env.get("PYTHONPATH", "")
    codegen = subprocess.run(
        [sys.executable, "-m", "gen.codegen", "--ir", args.ir,
         "--out", args.out, "--max-supernode", str(args.cap)],
        capture_output=True, text=True, env=env,
    )
    if codegen.returncode != 0:
        sys.stderr.write(codegen.stdout)
        sys.stderr.write(codegen.stderr)
        return codegen.returncode

    header = os.path.join(args.out, "model.h")
    with open(header, "r", encoding="utf-8") as handle:
        if "gsim_port_count" not in handle.read():
            sys.stderr.write(
                "G2 codegen lacks the gsim_port ABI; update G4_G2_PKG\n")
            return 2

    binary = os.path.join(args.out, "trace_model")
    command = [
        os.environ.get("CXX", "g++"), "-O2", "-std=c++17",
        "-I", args.out,
        os.path.join(args.out, "model.cpp"),
        TRACE_MAIN,
        "-o", binary,
    ]
    compile_result = subprocess.run(command, capture_output=True, text=True)
    if compile_result.returncode != 0:
        sys.stderr.write(compile_result.stdout)
        sys.stderr.write(compile_result.stderr)
        return compile_result.returncode

    compare = [name for name in args.compare.split(",") if name]
    wrapper = os.path.join(os.path.dirname(os.path.abspath(args.model)),
                           os.path.basename(args.model))
    with open(wrapper, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\n")
        handle.write('exec "%s" "$1"' % binary)
        for name in compare:
            handle.write(' "%s"' % name)
        handle.write("\n")
    os.chmod(wrapper, 0o755)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
