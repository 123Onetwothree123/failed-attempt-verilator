#!/usr/bin/env python3
"""Run the G1 extractor for one SV case under the shared build lock."""

import argparse
import os
import subprocess
import sys

BUILD_LOCK = os.environ.get("G4_BUILD_LOCK", "/home/abc/gsim-probe/build.lock")
DEFAULT_EXTRACTOR = "/home/abc/gsim-sv-proto-g1/ir/extract.py"
VERILATOR_ROOT = os.environ.get("VERILATOR_ROOT", "/home/abc/verilator")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sv", required=True)
    parser.add_argument("--ir", required=True)
    parser.add_argument("--top", default="top")
    parser.add_argument("--extractor",
                        default=os.environ.get("G4_G1_EXTRACTOR",
                                               DEFAULT_EXTRACTOR))
    args = parser.parse_args(argv[1:])

    outdir = os.path.join(os.path.dirname(os.path.abspath(args.ir)), "g1obj")
    os.makedirs(outdir, exist_ok=True)
    command = [
        "flock", BUILD_LOCK,
        sys.executable, args.extractor,
        "--verilator-json",
        "--top", args.top,
        "--out", args.ir,
        "--outdir", outdir,
        args.sv,
    ]
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", VERILATOR_ROOT)
    result = subprocess.run(command, capture_output=True, text=True, env=env)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv))
