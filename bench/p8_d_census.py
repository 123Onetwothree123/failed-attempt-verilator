#!/usr/bin/env python3
"""P8-D: class-0 field width/fanout/write-rate census."""
import sys
from collections import Counter

from gen.eir.codegen import _load_json, _Eir, _load_groups, _Model
from bench.p8_c_analyze import parse


def main():
    d = parse(sys.argv[1])
    steps = d["steps"]
    gc = d["gcount"]
    eir = _Eir(_load_json("out/eir/npc.eir.json"))
    groups = _load_groups("out/eir/npc.groups.g192.json", eir, 192)
    m = _Model(eir, groups, dirty_regs=True, activation="maskor")
    rows = []
    for nid, (c, idx) in m.field_idx.items():
        if c != 0:
            continue
        n = eir.node(nid)
        width = int(n.get("width", 64))
        fan = len(m.node_ext.get(nid, []))
        gid = m.group_of_node[nid]
        rate = gc[gid] / steps if gid < len(gc) else 0.0
        rows.append((nid, width, fan, rate))
    print("class-0 fields", len(rows), "storage B", len(rows) * 8)
    bw = Counter(w for _, w, _, _ in rows)
    print("width hist", sorted(bw.items()))
    bf = Counter(f for _, _, f, _ in rows)
    print("fanout hist", sorted(bf.items())[:12], "... max", max(bf))

    def bytes_for(w):
        return 1 if w <= 8 else 2 if w <= 16 else 4 if w <= 32 else 8

    def report(name, sel):
        b = sum(8 - bytes_for(w) for _, w, _, _ in sel)
        writes = sum(r for _, _, _, r in sel)
        print("%s: %d fields, save %d B, writes/step %.2f, raw 8B %d B"
              % (name, len(sel), b, writes, 8 * len(sel)))

    report("cold rate<0.01", [r for r in rows if r[3] < 0.01])
    report("cold rate<0.001", [r for r in rows if r[3] < 0.001])
    report("narrow<=32 fanout=1",
           [r for r in rows if r[1] <= 32 and r[2] == 1])
    report("narrow<=32 fanout<=2",
           [r for r in rows if r[1] <= 32 and r[2] <= 2])
    report("cold<0.01 or narrow/f1",
           [r for r in rows if r[3] < 0.01 or (r[1] <= 32 and r[2] == 1)])
    report("all class-0", rows)
    hot = sorted(rows, key=lambda r: -r[3])[:10]
    print("hottest fields (nid,width,fan,rate,bytes-for)",
          [(r[0], r[1], r[2], round(r[3], 3), bytes_for(r[1]))
           for r in hot])


if __name__ == "__main__":
    main()
