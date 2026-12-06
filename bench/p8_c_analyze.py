#!/usr/bin/env python3
"""P8-C: group activation-rate census from a --pass-profile build."""
import json
import re
import sys


def parse(path):
    out = {}
    with open(path) as f:
        for line in f:
            if line.startswith("PASSSTAT "):
                m = dict(re.findall(r"(steps|settles|dup|left_words)=(\d+)", line))
                out.update({k: int(v) for k, v in m.items()})
            elif line.startswith("GCOUNT"):
                out["gcount"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("FHIST"):
                out["fhist"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("BITFREQ"):
                out["bitfreq"] = [int(x) for x in line.split()[1:]]
    return out


def group_sizes(model_path):
    """Return per-gid (source bytes, statement lines) from settle chunks."""
    src = open(model_path).read()
    sizes = {}
    gid = 0
    for m in re.finditer(r"if \(f & 0x([0-9A-Fa-f]+)\) \{(.*?)\n    \}",
                         src, re.S):
        body = m.group(2)
        sizes[gid] = (len(body), body.count(";"))
        gid += 1
    return sizes


def main():
    d = parse(sys.argv[1])
    model = sys.argv[2] if len(sys.argv) > 2 else None
    steps = d["steps"]
    gc = d["gcount"]
    n = len(gc)
    tot = sum(gc)
    sizes = group_sizes(model) if model else {}
    rates = [c / steps for c in gc]
    buckets = [(0.0, 0.01), (0.01, 0.1), (0.1, 0.5), (0.5, 0.9),
               (0.9, 0.99), (0.99, 1.0001), (1.0001, 1e9)]
    print("steps", steps, "groups", n, "exec/step", round(tot / steps, 2))
    print("rate bucket: groups / exec share")
    for lo, hi in buckets:
        sel = [i for i in range(n) if lo <= rates[i] < hi]
        ex = sum(gc[i] for i in sel)
        print("  [%.2f,%.2f)  %4d (%.1f%%)  exec %8d (%.2f%%)"
              % (lo, hi, len(sel), 100 * len(sel) / n, ex,
                 100 * ex / tot))
    for thr in (0.9, 0.99):
        sel = [i for i in range(n) if rates[i] >= thr]
        ex = sum(gc[i] for i in sel)
        print("rate>=%.2f: %d groups (%.1f%%), exec %.2f%%"
              % (thr, len(sel), 100 * len(sel) / n, 100 * ex / tot))
        if sizes:
            ss = [(sizes.get(i, (0, 0))[0], sizes.get(i, (0, 0))[1], i,
                   gc[i]) for i in sel]
            ss.sort(key=lambda x: -x[3])
            print("  top by exec: gid, rate, bytes, stmts")
            for b, st, i, c in ss[:15]:
                print("    %4d %.3f %5d %4d" % (i, rates[i], b, st))
            for lim in (100, 200, 400, 800, 1600, 3200, 1 << 30):
                ss2 = [x for x in ss if x[0] <= lim]
                print("  bytes<=%5d: %3d groups, exec share %.2f%%"
                      % (lim, len(ss2), 100 * sum(x[3] for x in ss2) / tot))
    if sizes:
        alls = sorted(sizes.items(), key=lambda kv: -gc[kv[0]])
        print("hottest 20: gid rate bytes stmts exec/step")
        for i, (b, st) in alls[:20]:
            print("  %4d %.3f %5d %4d %.2f"
                  % (i, rates[i], b, st, gc[i] / steps))


if __name__ == "__main__":
    main()
