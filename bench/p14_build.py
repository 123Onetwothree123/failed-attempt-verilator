#!/usr/bin/env python3
"""Build one P14 candidate from a v1 IR through EIR, groups, model, binary."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gen.opt import pipeline, util  # noqa: E402

LOCK = "/home/abc/gsim-probe/build.lock"
MEMGUARD = "/home/abc/gsim-probe/memguard.sh"
TIME = "/home/abc/.local/bin/time"


def available_gb():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024 / 1024
    return 0.0


def run_step(cmd, tag, out, min_gb):
    stamp = out / ("%s.time.json" % tag)
    full = ["flock", LOCK, MEMGUARD, str(min_gb), "--",
            TIME, "-o", str(stamp), "--"] + list(cmd)
    print("+", " ".join(map(str, full)))
    start = time.monotonic()
    proc = subprocess.Popen(full, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    low = available_gb()
    while proc.poll() is None:
        low = min(low, available_gb())
        time.sleep(0.05)
    _, err = proc.communicate()
    if proc.returncode:
        raise SystemExit("step %s failed: %s" % (tag, err[-2000:]))
    info = json.loads(stamp.read_text()) if stamp.exists() else {}
    return {
        "wall_s": round(time.monotonic() - start, 3),
        "user_s": round(info.get("user", 0.0) + info.get("system", 0.0), 3),
        "maxrss_kb": info.get("memory"),
        "min_avail_gb": round(low, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ir", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--passes", default="")
    ap.add_argument("--extract-eq-fanout", type=int, default=0)
    ap.add_argument("--cost-budget", type=int)
    ap.add_argument("--cost-max-fanout", type=int)
    ap.add_argument("--cap", type=int, default=35)
    ap.add_argument("--cap-ops", type=int, default=192)
    ap.add_argument("--cxx", default="clang++")
    ap.add_argument("--flags", default="-O3 -std=c++17 -flto")
    ap.add_argument("--no-compile", action="store_true")
    a = ap.parse_args()

    out = a.out.resolve()
    (out / "model").mkdir(parents=True, exist_ok=True)
    opt_ir = out / "opt.ir.json"
    eir = out / "model.eir.json"
    groups = out / "model.groups.json"
    binary = out / "npc"
    steps = {}

    d = util.load(a.ir)
    passes = [x for x in a.passes.split(",") if x]
    stats = pipeline.run(d, passes)
    util.save(str(opt_ir), d)

    uses = util.uses(d)
    extract = []
    if a.extract_eq_fanout:
        extract = [o["id"] for o in d["ops"] if o["op"] == "eq"
                   and len(uses.get(o["id"], ())) >= a.extract_eq_fanout]
    build = [sys.executable, "-m", "gen.eir.build", "--ir", str(opt_ir),
             "--out", str(eir), "--policy", "cost"]
    if a.cost_budget is not None:
        build += ["--cost-budget", str(a.cost_budget)]
    if a.cost_max_fanout is not None:
        build += ["--cost-max-fanout", str(a.cost_max_fanout)]
    if extract:
        build += ["--extract", ",".join(map(str, extract))]
    steps["eir"] = run_step(build, "eir", out, 8)
    steps["group"] = run_step(
        [sys.executable, "-m", "gen.eir.group", "--eir", str(eir),
         "--out", str(groups), "--cap", str(a.cap),
         "--cap-ops", str(a.cap_ops)], "group", out, 8)
    steps["codegen"] = run_step(
        [sys.executable, "-m", "gen.eir.codegen", "--eir", str(eir),
         "--groups", str(groups), "--cap", str(a.cap_ops),
         "--out", str(out / "model"), "--dirty-regs",
         "--activation=maskor", "--lazy-pre", "--commit-changed"],
        "codegen", out, 8)
    if not a.no_compile:
        steps["compile"] = run_step(
            [a.cxx] + a.flags.split() + ["-I", str(out / "model"),
             str(out / "model" / "model.cpp"),
             str(ROOT / "bench" / "npc_main.cpp"), "-o", str(binary)],
            "compile", out, 8)

    eir_stats = json.load(open(eir))["stats"]
    group_stats = json.load(open(groups))["stats"]
    text = None
    if binary.exists():
        sec = subprocess.run(["size", "-A", str(binary)], capture_output=True,
                             text=True, check=True).stdout
        for line in sec.splitlines():
            f = line.split()
            if len(f) >= 2 and f[0] == ".text":
                text = int(f[1])
    doc = {
        "ir": str(Path(a.ir).resolve()),
        "opt_ir": str(opt_ir),
        "passes": passes,
        "pass_stats": stats,
        "ops": len(d["ops"]),
        "F": eir_stats["F"],
        "M": eir_stats["M"],
        "extra_inline_instances": eir_stats["extra_inline_instances"],
        "groups": group_stats["groups"],
        "cut_edges": group_stats["cut_edges"],
        "text": text,
        "extract_eq_fanout": a.extract_eq_fanout,
        "steps": steps,
        "maxrss_kb": max((s["maxrss_kb"] or 0 for s in steps.values()),
                         default=None),
        "min_avail_gb": min(s["min_avail_gb"] for s in steps.values()),
    }
    (out / "metrics.json").write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps(doc, indent=1))


if __name__ == "__main__":
    main()
