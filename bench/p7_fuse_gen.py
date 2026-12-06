#!/usr/bin/env python3
"""Build the EIR/groups/model for the P7 fusion-parameter recalibration."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IR = Path("/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json")
OUT = ROOT / "out" / "p7" / "fuse"

VARIANTS = {
    "m32": dict(max_expr_ops=32),
    "m128": dict(max_expr_ops=128),
    "m256": dict(max_expr_ops=256),
    "b4f8": dict(cost_budget=4),
    "b8f8": dict(cost_budget=8),
    "b6f4": dict(cost_max_fanout=4),
    "b4f4": dict(cost_budget=4, cost_max_fanout=4),
    "b8f4": dict(cost_budget=8, cost_max_fanout=4),
}
DEFAULT = dict(max_expr_ops=64, cost_budget=6, cost_max_fanout=8)


def run(cmd):
    subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)


def gen(name, params):
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "gen.eir.build", "--ir", str(IR),
           "--out", str(d / "eir.json"), "--policy", "cost", "--quiet"]
    cmd += ["--max-expr-ops", str(params["max_expr_ops"])]
    if params["cost_budget"] != DEFAULT["cost_budget"]:
        cmd += ["--cost-budget", str(params["cost_budget"])]
    if params["cost_max_fanout"] != DEFAULT["cost_max_fanout"]:
        cmd += ["--cost-max-fanout", str(params["cost_max_fanout"])]
    run(cmd)
    run([sys.executable, "-m", "gen.eir.group", "--eir", str(d / "eir.json"),
         "--out", str(d / "groups.json"), "--cap", "35", "--cap-ops", "192"])
    run([sys.executable, "-m", "gen.eir.codegen", "--eir", str(d / "eir.json"),
         "--groups", str(d / "groups.json"), "--cap", "192",
         "--out", str(d / "model"), "--dirty-regs"])
    stats = json.load(open(d / "model" / "stats.json"))
    eir = json.load(open(d / "eir.json"))
    src = (d / "model" / "model.cpp").stat().st_size
    return {
        "name": name,
        **params,
        "M": stats["M"],
        "F": stats["F"],
        "fields": stats["n_fields"],
        "groups": stats["groups"],
        "extra_inline": stats["extra_inline_instances"],
        "represented_ops": stats["represented_ops"],
        "model_bytes": src,
        "eir_bytes": (d / "eir.json").stat().st_size,
        "eir_stats": {k: eir["stats"].get(k) for k in
                      ("max_expr_ops", "nodes", "params")},
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    names = ["default"] + list(VARIANTS)
    rows = []
    for name in names:
        params = dict(DEFAULT)
        if name != "default":
            params.update(VARIANTS[name])
        row = gen(name, params)
        rows.append(row)
        print(json.dumps(row, sort_keys=True))
    with open(OUT / "variants.json", "w") as f:
        json.dump(rows, f, indent=1)


if __name__ == "__main__":
    main()
