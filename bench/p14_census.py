#!/usr/bin/env python3
"""Read-only census for the P14 normalization passes."""

import argparse
import collections
import json


def const_val(o):
    return int(o["value"], 0) if o["op"] == "const" else None


def eq_const(by, oid):
    o = by.get(oid)
    if o is None or o["op"] != "eq":
        return None
    a, b = o["args"]
    if by[b]["op"] == "const":
        return a, const_val(by[b])
    if by[a]["op"] == "const":
        return b, const_val(by[a])
    return None


def chain(by, root):
    pairs = []
    nodes = []
    x = None
    cur = root
    while True:
        o = by.get(cur)
        if o is None or o["op"] != "mux":
            break
        info = eq_const(by, o["args"][0])
        if info is None:
            break
        xx, c = info
        if x is None:
            x = xx
        elif xx != x:
            break
        pairs.append((c, o["args"][1]))
        nodes.append((cur, o["args"][0]))
        cur = o["args"][2]
    if not pairs:
        return None
    return x, pairs, cur, nodes


def classify(by, x, pairs, default):
    w = by[x]["width"]
    if w <= 0 or w > 12:
        return "wide"
    covered = {}
    for c, v in pairs:
        if c < 0 or c >= (1 << w) or c in covered:
            return "partial"
        covered[c] = v
    if len(covered) not in ((1 << w) - 1, 1 << w):
        return "partial"
    mapping = {}
    for c, v in covered.items():
        vo = by[v]
        if vo["op"] != "const":
            return "nonconst"
        mapping[c] = const_val(vo)
    if len(covered) == (1 << w) - 1:
        miss = next(i for i in range(1 << w) if i not in covered)
        do = by[default]
        if do["op"] != "const":
            return "nonconst"
        mapping[miss] = const_val(do)
    vals = [mapping[i] for i in range(1 << w)]
    if vals == list(range(1 << w)):
        return "identity"
    if len(set(vals)) == 1:
        return "constant"
    if len(set(vals)) == 2:
        return "two"
    if vals == [1 << i for i in range(1 << w)]:
        return "onehot"
    return "other"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    d = json.load(open(args.ir))
    ops = d["ops"]
    by = {o["id"]: o for o in ops}
    uses = collections.defaultdict(list)
    for o in ops:
        for a in o.get("args", ()):
            uses[a].append(o["id"])
    hist = collections.Counter(o["op"] for o in ops)

    ext = [o for o in ops if o["op"] in ("zext", "sext")]
    ext_arg = collections.Counter((o["op"], by[o["args"][0]]["op"])
                                  for o in ext)
    ext_width = collections.Counter((by[o["args"][0]]["width"], o["width"])
                                    for o in ext)

    chains = collections.Counter()
    seen = set()
    for o in ops:
        if o["op"] != "mux" or o["id"] in seen:
            continue
        ch = chain(by, o["id"])
        if ch is None:
            continue
        x, pairs, default, nodes = ch
        seen.update(mid for mid, _ in nodes)
        chains[classify(by, x, pairs, default)] += 1

    eqs = [o for o in ops if o["op"] == "eq"]
    eq_sig = collections.Counter()
    for o in eqs:
        a, b = o["args"]
        if by[b]["op"] == "const":
            eq_sig[(a, by[b]["width"], const_val(by[b]))] += 1
        elif by[a]["op"] == "const":
            eq_sig[(b, by[a]["width"], const_val(by[a]))] += 1
    eq_dup = sum(v - 1 for v in eq_sig.values() if v > 1)

    sigs = collections.Counter()
    const_ready = 0
    dead = 0
    pure = ("not", "neg", "and", "or", "xor", "add", "sub", "mul", "div",
            "mod", "shl", "shr", "sar", "eq", "ne", "lt", "le", "gt", "ge",
            "logand", "logor", "lognot", "redand", "redor", "redxor", "mux",
            "concat", "slice", "zext", "sext", "replicate")
    for o in ops:
        if o["op"] not in pure:
            continue
        sig = (o["op"], o["width"], tuple(o.get("args", ())),
               o.get("lsb"), o.get("count"), bool(o.get("signed")))
        sigs[sig] += 1
        if o.get("args") and all(by[a]["op"] == "const" for a in o["args"]):
            const_ready += 1
        if not uses[o["id"]] and o.get("dst") is None:
            dead += 1

    mux_sel = collections.Counter()
    for o in ops:
        if o["op"] == "mux":
            mux_sel[by[o["args"][0]]["op"]] += 1

    low_narrow = 0
    for p in ops:
        if p["op"] not in ("add", "sub", "mul", "not", "neg", "and", "or",
                           "xor", "shl", "shr"):
            continue
        us = uses[p["id"]]
        if not us:
            continue
        ok = True
        end = 0
        for u in us:
            uo = by[u]
            if uo["op"] != "slice" or uo.get("lsb", 0) != 0:
                ok = False
                break
            end = max(end, uo["width"])
        if ok and end < p["width"]:
            low_narrow += len(us)

    out = {
        "ir": args.ir,
        "ops": len(ops),
        "hist": dict(hist),
        "extends": len(ext),
        "extend_arg": {str(k): v for k, v in ext_arg.items()},
        "extend_width_top": [[list(k), v] for k, v in ext_width.most_common(12)],
        "case_chains": dict(chains),
        "eq": len(eqs),
        "eq_const": sum(eq_sig.values()),
        "eq_dup": eq_dup,
        "eq_fanout": dict(collections.Counter(
            len(uses[o["id"]]) for o in eqs)),
        "mux_sel": dict(mux_sel),
        "duplicate_pure": sum(v - 1 for v in sigs.values() if v > 1),
        "const_ready": const_ready,
        "dead_pure": dead,
        "low_slice_narrow": low_narrow,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
        f.write("\n")
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
