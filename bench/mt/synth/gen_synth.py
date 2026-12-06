#!/usr/bin/env python3
"""Generate the embarrassingly-parallel synthetic EIR benchmark.

The design is ``banks`` independent clocked cones.  Bank ``b`` owns one
32-bit state register and a chain of ``levels`` combinational levels.  Level 0
reads the register, every later level reads the previous level, the chain tail
drives both the bank's top output and the register next state.  There are no
cross-bank value dependencies; the only shared top inputs are ``clock`` and
``reset`` and neither participates in the logic.

Groups never cross a bank boundary.  The default is one group per bank; a
positive ``group_ops`` caps each group at that many primitive ops while keeping
whole banks on one slice.
"""

import argparse
import json
import os

WIDTH = 32


def _const(value):
    return {"const": str(value & ((1 << WIDTH) - 1)), "width": WIDTH,
            "signed": False}


def _op(name, *args):
    return {"op": name, "width": WIDTH, "signed": False, "args": list(args)}


def _tree_ops(tree):
    if "op" not in tree:
        return 0
    return 1 + sum(_tree_ops(arg) for arg in tree.get("args", ()))


def _k(bank, level, salt):
    h = (bank * 0x9E3779B1) ^ (level * 0x85EBCA77) ^ (salt * 0xC2B2AE3D)
    h ^= h >> 13
    h = (h * 0x27D4EB2F) & 0xFFFFFFFF
    return h | 1


def _level_expr(prev, bank, level):
    # One op per level, plus a second op every fourth level.  Average is
    # 1.25 primitive ops/level, which keeps the T=1 work per cycle above 20k.
    if level % 4 == 3:
        inner = _op("xor", prev, _const(_k(bank, level, 1)))
        return _op("add", inner, _const(_k(bank, level, 2)))
    if level % 2 == 0:
        return _op("xor", prev, _const(_k(bank, level, 1)))
    return _op("add", prev, _const(_k(bank, level, 1)))


def _level_ops(level):
    return 2 if level % 4 == 3 else 1


def build_eir(banks, levels, group_ops=0):
    out_base = 2 + banks
    vars_ = [
        {"id": 0, "name": "clock", "width": 1, "signed": False,
         "kind": "input", "top": True, "direction": "input"},
        {"id": 1, "name": "reset", "width": 1, "signed": False,
         "kind": "input", "top": True, "direction": "input"},
    ]
    for bank in range(banks):
        vars_.append({"id": 2 + bank, "name": "r%d" % bank, "width": WIDTH,
                      "signed": False, "kind": "reg", "top": False,
                      "init": "0"})
    for bank in range(banks):
        vars_.append({"id": out_base + bank, "name": "out%d" % bank,
                      "width": WIDTH, "signed": False, "kind": "output",
                      "top": True, "direction": "output"})

    nodes = [
        {"id": 0, "kind": "input", "width": 1, "signed": False, "var": 0,
         "mem": None, "expr": None},
        {"id": 1, "kind": "input", "width": 1, "signed": False, "var": 1,
         "mem": None, "expr": None},
    ]
    groups = []
    ops_per_bank = levels + levels // 4
    for bank in range(banks):
        chain_start = len(nodes)
        reg_nid = chain_start + levels
        prev = {"node": reg_nid}
        for level in range(levels):
            nid = len(nodes)
            expr = _level_expr(prev, bank, level)
            var = (out_base + bank) if level == levels - 1 else None
            nodes.append({"id": nid, "kind": "comb", "width": WIDTH,
                          "signed": False, "var": var, "mem": None,
                          "expr": expr,
                          "loc": "synth.sv:bank%d:%d" % (bank, level)})
            prev = {"node": nid}
        nodes.append({"id": reg_nid, "kind": "reg", "width": WIDTH,
                      "signed": False, "var": 2 + bank, "mem": None,
                      "expr": {"node": chain_start + levels - 1},
                      "loc": "synth.sv:bank%d:reg" % bank})
        members = list(range(chain_start, chain_start + levels))
        if group_ops <= 0:
            groups.append({"id": len(groups), "nodes": members + [reg_nid],
                           "sinks": []})
        else:
            chunk = []
            chunk_ops = 0
            for level, nid in enumerate(members):
                nop = _level_ops(level)
                if chunk and chunk_ops + nop > group_ops:
                    groups.append({"id": len(groups), "nodes": chunk,
                                   "sinks": []})
                    chunk = []
                    chunk_ops = 0
                chunk.append(nid)
                chunk_ops += nop
            chunk.append(reg_nid)
            groups.append({"id": len(groups), "nodes": chunk, "sinks": []})

    node_group = [0, 0] + [0] * (len(nodes) - 2)
    for grp in groups:
        for nid in grp["nodes"]:
            node_group[nid] = grp["id"]

    outputs = sorted([0, 1] + [out_base + b for b in range(banks)])
    total_ops = banks * ops_per_bank
    eir = {
        "format": "gsim-sv-eir",
        "version": 1,
        "design": "synth_banks_%d_x_%d" % (banks, levels),
        "clock": "clock",
        "reset": "reset",
        "reset_active_high": True,
        "vars": vars_,
        "nodes": nodes,
        "sinks": [],
        "outputs": outputs,
        "stats": {
            "banks": banks,
            "levels": levels,
            "ops_per_bank": ops_per_bank,
            "ops_per_cycle": total_ops,
            "F": total_ops,
            "M": len(nodes),
            "M_comb": banks * levels,
            "M_state": 2 + banks,
            "R": banks,
            "M_sink": 0,
        },
    }

    max_group_ops = 0
    for grp in groups:
        ops = 0
        for nid in grp["nodes"]:
            if nodes[nid]["kind"] == "reg":
                ops += 1
            else:
                ops += _tree_ops(nodes[nid]["expr"])
        max_group_ops = max(max_group_ops, ops)

    cut_edges = 0
    for node in nodes:
        if node.get("expr") is None:
            continue
        for ref in _tree_refs(node["expr"]):
            if (nodes[ref]["kind"] in ("comb", "mem_read")
                    and node_group[ref] != node_group[node["id"]]):
                cut_edges += 1

    groups_obj = {
        "format": "gsim-sv-eir-groups",
        "version": 1,
        "cap": group_ops if group_ops > 0 else max(levels + 1, 35),
        "node_group": node_group,
        "sink_group": [],
        "groups": groups,
        "stats": {
            "groups": len(groups),
            "cut_edges": cut_edges,
            "max_ops": max_group_ops,
            "node_cap": 0 if group_ops > 0 else levels + 1,
            "op_cap": group_ops,
        },
    }
    return eir, groups_obj, total_ops


def group_banks(groups, banks, levels):
    span = levels + 1
    result = []
    for grp in groups["groups"]:
        bank = (min(grp["nodes"]) - 2) // span
        if not 0 <= bank < banks:
            raise SystemExit("group %d does not start inside a bank"
                             % grp["id"])
        result.append(bank)
    return result


def owner_map(banks, threads, group_banks_list=None):
    if group_banks_list is None:
        group_banks_list = list(range(banks))
    owner = [(bank * threads) // banks for bank in group_banks_list]
    if sorted(set(owner)) != list(range(threads)):
        raise SystemExit("owner map leaves an empty slice for T=%d" % threads)
    return owner


def _tree_refs(tree):
    if "node" in tree:
        return [tree["node"]]
    refs = []
    for arg in tree.get("args", ()):
        refs.extend(_tree_refs(arg))
    return refs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--banks", type=int, default=32)
    ap.add_argument("--levels", type=int, default=1024)
    ap.add_argument("--group-ops", type=int, default=0,
                    help="0 = one group per bank; >0 = op cap per group")
    ap.add_argument("--threads", nargs="+", type=int, default=[1, 2, 4, 8])
    ap.add_argument("--out-dir", default="out/mt/synth")
    args = ap.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)
    eir, groups, total_ops = build_eir(args.banks, args.levels,
                                       group_ops=args.group_ops)
    eir_path = os.path.join(args.out_dir, "synth.eir.json")
    groups_path = os.path.join(args.out_dir, "synth.groups.json")
    with open(eir_path, "w") as handle:
        json.dump(eir, handle, separators=(",", ":"))
        handle.write("\n")
    with open(groups_path, "w") as handle:
        json.dump(groups, handle, separators=(",", ":"))
        handle.write("\n")
    for threads in args.threads:
        path = os.path.join(args.out_dir, "owner_t%d.json" % threads)
        owner = owner_map(args.banks, threads,
                          group_banks(groups, args.banks, args.levels))
        with open(path, "w") as handle:
            json.dump({"owner": owner}, handle)
            handle.write("\n")
    print(json.dumps({
        "banks": args.banks,
        "levels": args.levels,
        "group_ops": args.group_ops,
        "ops_per_cycle": total_ops,
        "nodes": len(eir["nodes"]),
        "groups": len(groups["groups"]),
        "eir": eir_path,
        "groups": groups_path,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
