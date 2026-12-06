#!/usr/bin/env python3
import argparse
import collections
import json


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def op_var(op):
    if op["op"] == "var":
        return op["var"]
    if op["op"] == "reg_next":
        return op["reg"]
    if op["op"] in ("mem_read", "mem_write"):
        return op["mem"]
    if op.get("dst") is not None:
        return op["dst"]
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ir")
    parser.add_argument("--keep", required=True,
                        help="comma-separated top output names to keep")
    parser.add_argument("--out", required=True)
    parser.add_argument("--drop-side-effects", action="store_true")
    parser.add_argument("--zero-undriven", action="store_true")
    args = parser.parse_args()

    design = load(args.ir)
    ops = design["ops"]
    vars_ = design["vars"]
    by_id = {var["id"]: var for var in vars_}
    op_by_id = {op["id"]: op for op in ops}
    if args.zero_undriven:
        fixed = 0
        for op in ops:
            if (op["op"] == "unsupported"
                    and op.get("reason", "").startswith("no driver")
                    and op.get("width", 0) <= 64):
                op["op"] = "const"
                op["value"] = "0"
                op.pop("reason", None)
                fixed += 1
        print(f"zeroed {fixed} undriven unsupported ops")

    keep_names = set(args.keep.split(","))
    keep_vars = {var["id"] for var in vars_ if var.get("top")
                 and var["name"] in keep_names}
    missing = sorted(keep_names - {by_id[i]["name"] for i in keep_vars})
    if missing:
        raise SystemExit(f"unknown keep outputs: {missing}")

    drivers = collections.defaultdict(list)
    for entry in design.get("drivers", []):
        drivers[entry["var"]].append(entry["op"])
    for op in ops:
        if op.get("dst") is not None:
            drivers[op["dst"]].append(op["id"])
    for lst in drivers.values():
        lst[:] = sorted(set(lst))
    reg_next = collections.defaultdict(list)
    mem_writes = collections.defaultdict(list)
    for op in ops:
        if op["op"] == "reg_next":
            reg_next[op["reg"]].append(op["id"])
        elif op["op"] == "mem_write":
            mem_writes[op["mem"]].append(op["id"])

    needed_ops = set()
    needed_vars = {
        var["id"] for var in vars_
        if var.get("top") and var["kind"] == "input"
    }
    work = []

    def add_var(var_id):
        if var_id in needed_vars:
            return
        needed_vars.add(var_id)
        for op_id in drivers.get(var_id, []):
            work.append(op_id)
        for op_id in reg_next.get(var_id, []):
            work.append(op_id)

    for var_id in keep_vars:
        add_var(var_id)

    for op in ops:
        if op["op"] in ("fwrite", "display", "finish") and not args.drop_side_effects:
            work.append(op["id"])
        if op["op"] == "mem_write":
            work.append(op["id"])

    while work:
        op_id = work.pop()
        if op_id in needed_ops:
            continue
        needed_ops.add(op_id)
        op = op_by_id[op_id]
        for arg in op.get("args", []):
            work.append(arg)
        var_id = op_var(op)
        if var_id is not None:
            add_var(var_id)
        if op["op"] == "mem_read":
            mem = op["mem"]
            needed_vars.add(mem)
            for write_id in mem_writes.get(mem, []):
                work.append(write_id)

    keep_ops = [op for op in ops if op["id"] in needed_ops]
    op_map = {op["id"]: idx for idx, op in enumerate(keep_ops)}
    var_order = [var for var in vars_ if var["id"] in needed_vars]
    var_map = {var["id"]: idx for idx, var in enumerate(var_order)}

    out_ops = []
    for op in keep_ops:
        new = dict(op)
        new["id"] = op_map[op["id"]]
        new["args"] = [op_map[arg] for arg in op.get("args", [])]
        if op.get("dst") is not None and op["dst"] in var_map:
            new["dst"] = var_map[op["dst"]]
        for field in ("var", "reg", "mem"):
            if op.get(field) is not None and op[field] in var_map:
                new[field] = var_map[op[field]]
        if op.get("fmt_args"):
            new["fmt_args"] = [op_map[arg] for arg in op["fmt_args"]]
        out_ops.append(new)
    out_vars = []
    for var in var_order:
        new = dict(var)
        new["id"] = var_map[var["id"]]
        if var.get("reset") and var["reset"].get("signal") in var_map:
            new["reset"] = dict(var["reset"])
            new["reset"]["signal"] = var_map[var["reset"]["signal"]]
        out_vars.append(new)

    out = {
        "format": design["format"],
        "version": design["version"],
        "design": design.get("design"),
        "clock": design.get("clock"),
        "reset": design.get("reset"),
        "reset_active_high": design.get("reset_active_high", True),
        "vars": out_vars,
        "ops": out_ops,
        "drivers": [
            {"var": var_map[entry["var"]], "op": op_map[entry["op"]]}
            for entry in design.get("drivers", [])
            if entry["var"] in var_map and entry["op"] in op_map
        ],
        "outputs": [
            var_map[i] for i in sorted(needed_vars)
            if i in var_map and by_id[i].get("top")
        ],
        "stats": {
            "n_vars": len(out_vars),
            "n_ops": len(out_ops),
            "n_regs": sum(1 for var in out_vars if var["kind"] == "reg"),
            "n_mems": sum(1 for var in out_vars if var["kind"] == "mem"),
            "max_width": max((op.get("width", 0) for op in out_ops), default=0),
            "unsupported": [
                op for op in out_ops if op["op"] == "unsupported"
            ],
            "pruned_from": {
                "n_ops": len(ops),
                "n_vars": len(vars_),
            },
        },
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1)
        handle.write("\n")
    print(f"pruned ops {len(ops)} -> {len(out_ops)}, vars {len(vars_)} -> {len(out_vars)}")


if __name__ == "__main__":
    main()
