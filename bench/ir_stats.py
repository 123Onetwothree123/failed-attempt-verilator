#!/usr/bin/env python3
import argparse
import collections
import json
import sys


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ir")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    design = load(args.ir)
    if design.get("format") != "gsim-sv-ir":
        raise SystemExit("not a gsim-sv-ir file")
    ops = design["ops"]
    vars_ = design["vars"]
    by_op = collections.Counter(op["op"] for op in ops)
    by_kind = collections.Counter(var["kind"] for var in vars_)
    widths = collections.Counter(op.get("width", 0) for op in ops)
    var_widths = collections.Counter(var.get("width", 0) for var in vars_)
    fanout = collections.Counter()
    fanin = {}
    for op in ops:
        fanin[op["id"]] = len(op.get("args", []))
        for arg in op.get("args", []):
            fanout[arg] += 1
    wide_ops = [op for op in ops if op.get("width", 0) > 64]
    wide_live = [
        op for op in wide_ops
        if op["op"] not in ("const",) and fanout[op["id"]] > 0
    ]
    top_vars = [var for var in vars_ if var.get("top")]
    out = {
        "design": design.get("design"),
        "n_vars": len(vars_),
        "n_ops": len(ops),
        "n_regs": by_kind.get("reg", 0),
        "n_mems": by_kind.get("mem", 0),
        "n_inputs": by_kind.get("input", 0),
        "n_outputs": by_kind.get("output", 0),
        "max_width": max(widths) if widths else 0,
        "max_var_width": max(var_widths) if var_widths else 0,
        "n_wide_ops": len(wide_ops),
        "n_wide_live_ops": len(wide_live),
        "n_width_gt_128": sum(1 for op in ops if op.get("width", 0) > 128),
        "op_counts": dict(sorted(by_op.items())),
        "width_top": widths.most_common(12),
        "top_vars": [
            {
                "name": var["name"],
                "width": var["width"],
                "kind": var["kind"],
                "direction": var.get("direction"),
            }
            for var in top_vars
        ],
        "outdeg0": sum(1 for op in ops if fanout[op["id"]] == 0),
        "outdeg1": sum(1 for op in ops if fanout[op["id"]] == 1),
        "indeg0": sum(1 for op in ops if fanin.get(op["id"], 0) == 0),
        "indeg1": sum(1 for op in ops if fanin.get(op["id"], 0) == 1),
        "unsupported": [
            op for op in ops if op["op"] == "unsupported"
        ][:20],
    }
    if args.json:
        json.dump(out, sys.stdout, indent=1)
        sys.stdout.write("\n")
        return
    for key, value in out.items():
        if key in ("op_counts", "width_top", "top_vars", "unsupported"):
            print(f"{key}:")
            if isinstance(value, dict):
                for k, v in value.items():
                    print(f"  {k}: {v}")
            else:
                for item in value:
                    print(f"  {item}")
        else:
            print(f"{key}: {value}")


if __name__ == "__main__":
    main()
