#!/usr/bin/env python3
"""P13: fold census + attribution JSON into the comparison table used by
FE-CENSUS.md.  Read-only; writes bench/results/p13/compare.json."""

import argparse
import json
import os

ORDER = ("gsim_topo", "gsim_final", "ast", "v1ir", "v1pruned", "eir")
LABEL = {
    "gsim_topo": "GSIM TopoSort (raw FIRRTL)",
    "gsim_final": "GSIM Final (post-opt)",
    "ast": "Verilator AST (pre-extract)",
    "v1ir": "v1 IR (raw extract)",
    "v1pruned": "v1 IR pruned (EIR input)",
    "eir": "EIR (fused)",
}


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def ratio(a, b):
    return round(a / b, 3) if b else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", default="bench/results/p13")
    args = ap.parse_args(argv)

    census = {name: load(os.path.join(args.dir, name + ".json"))
              for name in ORDER}
    attrib = load(os.path.join(args.dir, "attrib.json"))

    rows = {}
    for name in ORDER:
        d = census[name]
        s = d["op_summary"]
        rows[name] = {
            "label": LABEL[name],
            "graph_count": d.get("ops") or d.get("nodes")
                           or d.get("assignments"),
            "data_ops": s["data_ops"],
            "computation_ops": s["computation_ops"],
            "structural_ops": s["structural_ops"],
            "canon_ops": s["canon_ops"],
            "max_width": d.get("max_width"),
            "cone_ops_mean": d.get("cone_ops_pct", {}).get("mean"),
            "support_mean": d.get("support_pct", {}).get("mean"),
            "support_p50": d.get("support_pct", {}).get("p50"),
            "support_bits_mean": d.get("support_bits_pct", {}).get("mean"),
            "tree_mean": d.get("tree_size_pct", {}).get("mean")
                         or d.get("assign_op_pct", {}).get("mean"),
            "gen_vars": d.get("gen_vars"),
        }

    derived = {
        "ratios": {
            "v1ir_over_gsim_topo_data_ops": ratio(
                rows["v1ir"]["data_ops"], rows["gsim_topo"]["data_ops"]),
            "ast_over_gsim_topo_data_ops": ratio(
                rows["ast"]["data_ops"], rows["gsim_topo"]["data_ops"]),
            "v1pruned_over_gsim_topo_data_ops": ratio(
                rows["v1pruned"]["data_ops"], rows["gsim_topo"]["data_ops"]),
            "v1pruned_over_v1ir_data_ops": ratio(
                rows["v1pruned"]["data_ops"], rows["v1ir"]["data_ops"]),
            "eir_over_v1pruned_data_ops": ratio(
                rows["eir"]["data_ops"], rows["v1pruned"]["data_ops"]),
            "gsim_final_over_gsim_topo": ratio(
                rows["gsim_final"]["data_ops"], rows["gsim_topo"]["data_ops"]),
            "gsim_final_over_v1pruned": ratio(
                rows["gsim_final"]["data_ops"], rows["v1pruned"]["data_ops"]),
            "support_count_ratio_pruned_over_gsim": ratio(
                rows["v1pruned"]["support_mean"], rows["gsim_topo"]["support_mean"]),
            "support_bits_ratio_pruned_over_gsim": ratio(
                rows["v1pruned"]["support_bits_mean"],
                rows["gsim_topo"]["support_bits_mean"]),
        },
        "eir_duplication": {
            "extra_inline_instances": census["eir"]["declared_stats"]
                                      .get("extra_inline_instances"),
            "represented_unique_ops": census["eir"]["declared_stats"]
                                      .get("v1_pure_ops"),
            "mux_unique": rows["v1pruned"]["canon_ops"].get("mux"),
            "mux_instances": rows["eir"]["canon_ops"].get("mux"),
            "mux_extra": (rows["eir"]["canon_ops"].get("mux", 0)
                          - rows["v1pruned"]["canon_ops"].get("mux", 0)),
            "eq_unique": rows["v1pruned"]["canon_ops"].get("eq"),
            "eq_instances": rows["eir"]["canon_ops"].get("eq"),
            "eq_extra": (rows["eir"]["canon_ops"].get("eq", 0)
                         - rows["v1pruned"]["canon_ops"].get("eq", 0)),
        },
        "attribution": attrib,
    }
    extra = derived["eir_duplication"]
    extra["mux_eq_share_of_extra_inline"] = ratio(
        extra["mux_extra"] + extra["eq_extra"],
        extra["extra_inline_instances"] or 1)

    out = {"rows": rows, "derived": derived}
    path = os.path.join(args.dir, "compare.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print("wrote", path)
    print(json.dumps(derived["ratios"], indent=1))
    print(json.dumps(extra, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
