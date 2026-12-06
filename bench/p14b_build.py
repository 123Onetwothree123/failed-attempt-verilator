#!/usr/bin/env python3
"""P14b: rebuild the casefold model at a codegen parameter point.

Unlike bench/p14_build.py this can reuse one EIR and one group file per cap
across the settle-chunk / activation grid, which is what the P14b rescan
needs.  Every step uses build.lock + memguard 8.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gen.opt import pipeline, util  # noqa: E402
import p14_build  # noqa: E402

CAPS = (96, 128, 160, 192, 224, 256)
CHUNKS = (2, 4, 8)
ACTS = ("maskor", "branch")


def model_dir(out, cap, chunk, act):
    return out / "models" / ("g%d-c%d-%s" % (cap, chunk, act))


def text_size(binary):
    sec = subprocess.run(["size", "-A", str(binary)], capture_output=True,
                         text=True, check=True).stdout
    for line in sec.splitlines():
        f = line.split()
        if len(f) >= 2 and f[0] == ".text":
            return int(f[1])
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ir", default=str(
        Path("/home/abc/gsim-sv-proto-p14/out/stage1/"
             "npc-n1-casefold.ir.json")))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--passes", default="")
    ap.add_argument("--eir", default=None)
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--cap-ops", type=int, default=192)
    ap.add_argument("--chunk", type=int, default=4)
    ap.add_argument("--activation", choices=ACTS, default="maskor")
    ap.add_argument("--cxx", default="clang++")
    ap.add_argument("--flags", default="-O3 -std=c++17 -flto")
    ap.add_argument("--no-compile", action="store_true")
    a = ap.parse_args()

    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    opt_ir = out / ("opt.ir.json")
    eir = Path(a.eir).resolve() if a.eir else out / "model.eir.json"
    eir_steps = {}

    if not eir.exists():
        d = util.load(a.ir)
        passes = [x for x in a.passes.split(",") if x]
        stats = pipeline.run(d, passes)
        util.save(str(opt_ir), d)
        eir_steps["opt"] = stats
        build = [sys.executable, "-m", "gen.eir.build", "--ir", str(opt_ir),
                 "--out", str(eir), "--policy", "cost"]
        eir_steps["eir"] = p14_build.run_step(build, "eir", out, 8)
        print(json.dumps({"eir": eir_steps}, indent=1), flush=True)

    points = [(a.cap_ops, a.chunk, a.activation)]
    if a.sweep:
        points = [(c, k, act) for c in CAPS for k in CHUNKS for act in ACTS]

    caps = sorted({c for c, _, _ in points})
    groups = {}
    for cap in caps:
        g = out / "groups" / ("g%d.json" % cap)
        g.parent.mkdir(parents=True, exist_ok=True)
        if not g.exists():
            st = p14_build.run_step(
                [sys.executable, "-m", "gen.eir.group", "--eir", str(eir),
                 "--out", str(g), "--cap", "35", "--cap-ops", str(cap)],
                "group-g%d" % cap, out, 8)
            print("group g%d %s" % (cap, json.dumps(st)), flush=True)
        groups[cap] = g

    eir_stats = json.load(open(eir))["stats"]
    rows = []
    for cap, chunk, act in points:
        mdir = model_dir(out, cap, chunk, act)
        mdir.mkdir(parents=True, exist_ok=True)
        rec = {"cap_ops": cap, "chunk": chunk, "activation": act,
               "model": str(mdir / "model")}
        if not (mdir / "model" / "model.cpp").exists():
            rec["codegen"] = p14_build.run_step(
                [sys.executable, "-m", "gen.eir.codegen", "--eir", str(eir),
                 "--groups", str(groups[cap]), "--cap", str(cap),
                 "--out", str(mdir / "model"), "--dirty-regs",
                 "--activation", act, "--settle-chunk", str(chunk),
                 "--lazy-pre", "--commit-changed"], "codegen", mdir, 8)
        binary = mdir / "npc"
        if not a.no_compile and not binary.exists():
            rec["compile"] = p14_build.run_step(
                [a.cxx] + a.flags.split() + ["-I", str(mdir / "model"),
                 str(mdir / "model" / "model.cpp"),
                 str(ROOT / "bench" / "npc_main.cpp"), "-o", str(binary)],
                "compile", mdir, 8)
        if binary.exists():
            rec["text"] = text_size(binary)
        gstats = json.load(open(groups[cap]))["stats"]
        rec.update({"F": eir_stats["F"], "M": eir_stats["M"],
                    "groups": gstats["groups"],
                    "cut_edges": gstats["cut_edges"],
                    "binary": str(binary)})
        rows.append(rec)
        print(json.dumps(rec), flush=True)

    (out / "build.json").write_text(json.dumps(
        {"eir": str(eir), "points": rows}, indent=1) + "\n")
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
