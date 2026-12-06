#!/usr/bin/env python3
"""Run every N2 expression test: fixtures, focused patterns, bits, cost."""

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ("test_patterns.py", "test_bits.py", "test_cost.py",
           "test_p14.py")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--npc", help="short-trace check on this IR (e.g. out/stage0.ir.json)")
    a = ap.parse_args(argv)
    cmds = [[sys.executable, os.path.join(HERE, s)] for s in SCRIPTS]
    fixtures = [sys.executable, os.path.join(HERE, "run_fixtures.py"),
                "--cycles", str(a.cycles), "--seed", str(a.seed)]
    if a.npc:
        fixtures.extend(["--npc", a.npc])
    cmds.append(fixtures)
    failures = 0
    for cmd in cmds:
        rc = subprocess.call(cmd)
        if rc != 0:
            failures += 1
    print("RESULT %s failures=%d suites=%d"
          % ("PASS" if failures == 0 else "FAIL", failures, len(cmds)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
