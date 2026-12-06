#!/usr/bin/env python3
import argparse
import json
import sys

REQUIRED_INPUTS = {
    "clock", "reset", "ram_init_valid", "ram_init_index", "ram_init_data",
    "uart_rx_valid", "uart_rx_data", "uart_print_enable",
    "debug_gpr_raddr", "debug_fpr_raddr",
}
REQUIRED_OUTPUTS = {
    "uart_tx_valid", "uart_tx_data", "trap_valid", "trap_pc", "trap_pc_hi",
    "debug_gpr_rdata", "debug_gpr_rdata_hi", "debug_commit",
    "debug_instructions",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ir")
    parser.add_argument("--allow-unsupported", action="store_true")
    args = parser.parse_args()
    with open(args.ir, "r", encoding="utf-8") as handle:
        design = json.load(handle)
    errors = []
    if design.get("format") != "gsim-sv-ir" or design.get("version") != 1:
        errors.append("bad format/version")
    if design.get("design") != "riscv32e_npc_SimTop":
        errors.append(f"design is {design.get('design')!r}")
    if design.get("clock") != "clock" or design.get("reset") != "reset":
        errors.append("clock/reset names")
    by_name = {v["name"]: v for v in design["vars"] if v.get("top")}
    for name in sorted(REQUIRED_INPUTS):
        var = by_name.get(name)
        if var is None or var["kind"] != "input":
            errors.append(f"missing top input {name}")
    for name in sorted(REQUIRED_OUTPUTS):
        if name not in by_name:
            errors.append(f"missing top output {name}")
    for var in design["vars"]:
        if var["kind"] == "mem" and var.get("array", {}).get("depth", 0) >= (1 << 20):
            if var["array"]["depth"] != 16777216:
                errors.append(f"unexpected large RAM depth for {var['name']}")
    unsupported = [op for op in design["ops"] if op["op"] == "unsupported"]
    if unsupported and not args.allow_unsupported:
        errors.append(f"{len(unsupported)} unsupported ops")
        for op in unsupported[:10]:
            errors.append(f"  {op.get('loc')}: {op.get('reason')}")
    if len(design["ops"]) < 1000:
        errors.append(f"only {len(design['ops'])} ops; extraction looks incomplete")
    regs = [v for v in design["vars"] if v["kind"] == "reg"]
    if len(regs) < 100:
        errors.append(f"only {len(regs)} regs")
    for op in design["ops"]:
        for arg in op.get("args", []):
            if not isinstance(arg, int) or arg >= op["id"]:
                errors.append(f"op {op['id']} non-topological arg {arg}")
                break
    if errors:
        for error in errors:
            print("FAIL:", error)
        return 1
    print("OK:", len(design["ops"]), "ops,", len(design["vars"]), "vars,",
          len(regs), "regs,", len([v for v in design["vars"] if v["kind"] == "mem"]),
          "mems, max width", design.get("stats", {}).get("max_width"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
