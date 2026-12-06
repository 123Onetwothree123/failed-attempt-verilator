"""IR census used by every Stage 1 workstream.

Usage:
  python3 -m gen.opt.census --ir out/m2/npc.ir.json
  python3 -m gen.opt.census --ir ... --groups --json-out out/census.json

Metric names follow STAGE1-PROGRAM.md: F flat ops, M materialized nodes,
C cross-group edges, A active ops/cycle (reported by the generated model, not
here).  M counts registers, memories, inputs, top outputs, multi-use values and
sinks -- the GSIM-comparable node count.
"""

import argparse
import collections
import json

from . import util

WIDTH_BUCKETS = (("<=1", 1), ("2-8", 8), ("9-32", 32), ("33-64", 64),
                 ("65-128", 128), (">128", 1 << 30))

SLICE_PARENTS = ("mux", "not", "zext", "sext", "and", "or", "add", "sub",
                 "shl", "shr", "sar", "concat", "slice", "var", "const",
                 "eq", "redor", "redand", "or", "replicate")


def width_bucket(w):
    for name, limit in WIDTH_BUCKETS:
        if w <= limit:
            return name
    return ">128"


def census(d, want_groups=False, want_patterns=True):
    by_id = util.op_map(d)
    vmaps = util.var_map(d)
    use = util.uses(d)
    ops = d["ops"]
    data_ops = [o for o in ops if o["op"] != "const"]

    out = {}
    out["design"] = d.get("design")
    out["ops"] = len(ops)
    out["consts"] = sum(1 for o in ops if o["op"] == "const")
    out["data_ops"] = len(data_ops)
    out["vars"] = len(d["vars"])
    out["var_kinds"] = dict(collections.Counter(v["kind"]
                                                for v in d["vars"]))
    out["op_hist"] = dict(collections.Counter(o["op"] for o in ops)
                          .most_common())
    out["width_hist"] = dict(collections.Counter(
        width_bucket(o["width"]) for o in ops))
    out["signed_ops"] = sum(1 for o in ops if o.get("signed"))
    out["wide_ops"] = sum(1 for o in ops if o["width"] > 64)
    out["very_wide_ops"] = sum(1 for o in ops if o["width"] > 128)
    out["max_width"] = max(o["width"] for o in ops)

    fan = [(oid, len(u)) for oid, u in use.items()]
    out["edges"] = sum(n for _, n in fan)
    out["values_with_uses"] = len(fan)
    out["multi_use_values"] = sum(1 for _, n in fan if n > 1)
    out["max_fanout"] = max(n for _, n in fan) if fan else 0
    out["fanout_hist"] = dict(collections.Counter(
        str(n) if n <= 8 else ">8" for _, n in fan))

    out["dead_pure_ops"] = sum(
        1 for o in ops
        if util.is_pure(o) and not use.get(o["id"]))

    multi = sum(1 for o in ops
                if util.is_pure(o) and len(use.get(o["id"], ())) > 1)
    regs = out["var_kinds"].get("reg", 0)
    mems = out["var_kinds"].get("mem", 0)
    inputs = out["var_kinds"].get("input", 0)
    outputs = len(d.get("outputs", ()))
    sinks = sum(1 for o in ops if o["op"] in util.SIDE_EFFECT_OPS)
    out["materialized_nodes"] = (multi + regs + mems + inputs + outputs
                                 + sinks)
    out["materialized_parts"] = {
        "multi_use_values": multi, "regs": regs, "mems": mems,
        "inputs": inputs, "outputs": outputs, "sinks": sinks}

    sigs = collections.Counter()
    for o in ops:
        if not util.is_pure(o):
            continue
        sig = (o["op"], o["width"], bool(o.get("signed")),
               tuple(o.get("args", ())), o.get("lsb"), o.get("count"))
        sigs[sig] += 1
    out["unique_expressions"] = len(sigs)
    out["duplicate_instances"] = sum(v - 1 for v in sigs.values() if v > 1)
    dup_by_op = collections.Counter()
    for sig, n in sigs.items():
        if n > 1:
            dup_by_op[sig[0]] += n - 1
    out["duplicate_by_op"] = dict(dup_by_op.most_common())

    per_op = {}
    const_ids = set()
    for o in ops:
        if o["op"] == "const":
            const_ids.add(o["id"])
        e = per_op.setdefault(o["op"], {
            "ops": 0, "multi_use": 0, "max_fanout": 0, "width_max": 0,
            "width_hist": collections.Counter()})
        e["ops"] += 1
        n = len(use.get(o["id"], ()))
        if n > 1:
            e["multi_use"] += 1
        e["max_fanout"] = max(e["max_fanout"], n)
        e["width_max"] = max(e["width_max"], o["width"])
        e["width_hist"][width_bucket(o["width"])] += 1
    for e in per_op.values():
        e["width_hist"] = dict(e["width_hist"])
    out["per_op"] = {k: per_op[k] for k in sorted(per_op)}

    all_const = collections.Counter()
    alias = collections.Counter()
    for o in ops:
        args = o.get("args", ())
        if util.is_pure(o) and args and all(a in const_ids for a in args):
            all_const[o["op"]] += 1
        if o["op"] in ("zext", "sext") and args:
            if by_id[args[0]]["width"] == o["width"]:
                alias[o["op"] + "_same_width"] += 1
        elif o["op"] == "slice" and args:
            if o.get("lsb", 0) == 0 and by_id[args[0]]["width"] == o["width"]:
                alias["slice_full"] += 1
        elif o["op"] == "concat" and len(args) == 1:
            alias["concat_one"] += 1
        elif o["op"] == "replicate" and o.get("count") == 1:
            alias["replicate_one"] += 1
    out["all_const_args"] = dict(all_const.most_common())
    out["alias_candidates"] = dict(alias.most_common())

    dead = set()
    for o in reversed(ops):
        if not (util.is_pure(o) or o["op"] == "mem_read"):
            continue
        us = use.get(o["id"], ())
        if not us or all(u in dead for u in us):
            dead.add(o["id"])
    out["dead_cone_ops"] = len(dead)
    out["dead_cone_by_op"] = dict(collections.Counter(
        by_id[i]["op"] for i in dead).most_common())

    if want_patterns:
        pat = collections.Counter()
        for o in ops:
            op = o["op"]
            a = [by_id[x] for x in o.get("args", ())]
            if op == "slice" and a:
                pat["slice_of_" + a[0]["op"]] += 1
            elif op == "zext" and a:
                pat["zext_of_" + a[0]["op"]] += 1
            elif op == "mux" and len(a) == 3:
                c, t, e = a
                if t["id"] == e["id"]:
                    pat["mux_same"] += 1
                if c["op"] == "const":
                    pat["mux_const_cond"] += 1
                if t["op"] == "const" and e["op"] == "const":
                    pat["mux_const_const"] += 1
                pat["mux_%s_%s" % (t["op"], e["op"])] += 1
            elif op == "eq" and len(a) == 2:
                x, y = a
                if x["id"] == y["id"]:
                    pat["eq_same"] += 1
                if "const" in (x["op"], y["op"]):
                    pat["eq_const"] += 1
                if (x["op"] == "slice") != (y["op"] == "slice") and \
                        "const" in (x["op"], y["op"]):
                    pat["eq_slice_const"] += 1
                if (x["op"] == "zext") != (y["op"] == "zext") and \
                        "const" in (x["op"], y["op"]):
                    pat["eq_zext_const"] += 1
            elif op in ("and", "or") and len(a) == 2:
                if a[0]["id"] == a[1]["id"]:
                    pat[op + "_same"] += 1
            elif op == "not" and a and a[0]["op"] == "not":
                pat["not_not"] += 1
        out["patterns"] = dict(pat.most_common())

    if want_groups:
        from .. import group as group_mod
        from .. import ir as ir_mod
        g = group_mod.partition(ir_mod.IR(d), cap=35)
        cut = 0
        for o in ops:
            gid = g.group_of.get(o["id"])
            if gid is None:
                continue
            for a in o.get("args", ()):
                if a in g.group_of and g.group_of[a] != gid:
                    cut += 1
        out["groups"] = len(g.groups)
        out["group_avg_ops"] = round(
            sum(len(x) for x in g.groups) / max(1, len(g.groups)), 2)
        out["group_max_ops"] = max((len(x) for x in g.groups), default=0)
        out["cross_group_edges"] = cut
        out["reported_cut_edges"] = g.stats.get("cut_edges")
    return out


def print_census(c):
    keys = ("ops", "consts", "data_ops", "vars", "edges",
            "multi_use_values", "max_fanout", "dead_pure_ops",
            "unique_expressions", "duplicate_instances",
            "materialized_nodes", "wide_ops", "very_wide_ops", "max_width")
    for k in keys:
        print("%-24s %s" % (k, c.get(k)))
    print("%-24s %s" % ("var_kinds", c.get("var_kinds")))
    print("%-24s %s" % ("width_hist", c.get("width_hist")))
    print("%-24s %s" % ("materialized_parts", c.get("materialized_parts")))
    print("%-24s %s" % ("op_hist", c.get("op_hist")))
    if "patterns" in c:
        print("patterns:")
        for k, v in c["patterns"].items():
            if v >= 50:
                print("  %7d %s" % (v, k))
    if "groups" in c:
        print("%-24s %s" % ("groups", c["groups"]))
        print("%-24s %s" % ("group_avg/max", "%s/%s" % (
            c["group_avg_ops"], c["group_max_ops"])))
        print("%-24s %s" % ("cross_group_edges", c["cross_group_edges"]))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ir", required=True)
    ap.add_argument("--groups", action="store_true")
    ap.add_argument("--json-out")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    c = census(util.load(a.ir), want_groups=a.groups)
    if not a.quiet:
        print_census(c)
    if a.json_out:
        with open(a.json_out, "w") as f:
            json.dump(c, f, indent=2, sort_keys=True)
            f.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
