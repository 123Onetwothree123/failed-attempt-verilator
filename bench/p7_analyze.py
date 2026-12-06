#!/usr/bin/env python3
"""Parse P7 pass-profile output (PASSSTAT/REGSTAT/GCOUNT/FHIST/BITFREQ)."""

import json
import re
import sys


def parse(path):
    out = {}
    words = {}
    with open(path) as f:
        for line in f:
            if line.startswith("PASSSTAT "):
                for name, vals in re.findall(r"(\w+)\[([^\]]+)\]", line):
                    words[name] = {k: int(v) for k, v in
                                   (p.split("=") for p in vals.split())}
                m = dict(re.findall(r"(steps|settles|dup)=(\d+)", line))
                out.update({k: int(v) for k, v in m.items()})
            elif line.startswith("REGSTAT "):
                out.update({k: int(v) for k, v in
                            re.findall(r"(\w+)=(\d+)", line)})
            elif line.startswith("GCOUNT"):
                out["gcount"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("FHIST"):
                out["fhist"] = [int(x) for x in line.split()[1:]]
            elif line.startswith("BITFREQ"):
                out["bitfreq"] = [int(x) for x in line.split()[1:]]
    out["phases"] = words
    return out


def main():
    d = parse(sys.argv[1])
    steps = d["steps"]
    print("steps", steps, "settles", d["settles"],
          "settles/step", round(d["settles"] / steps, 3),
          "dup/step", round(d["dup"] / steps, 4),
          "left_words/step", round(d["left_words"] / steps, 4))
    for ph in ("pre", "post"):
        p = d["phases"][ph]
        print(ph, {k: round(v / steps, 3) for k, v in p.items()})
    print("reg evals/step", round(d["evals"] / steps, 2),
          "changes/step", round(d["changes"] / steps, 2),
          "act/step", round(d["act"] / steps, 2),
          "change_rate", round(d["changes"] / d["evals"], 4))
    gc = d["gcount"]
    order = sorted(range(len(gc)), key=lambda i: -gc[i])
    tot = sum(gc)
    print("groups", len(gc), "exec/step", round(tot / steps, 2))
    top = {}
    for frac in (0.05, 0.1, 0.2):
        k = max(1, int(len(gc) * frac))
        sel = order[:k]
        top[frac] = round(sum(gc[i] for i in sel) / tot, 4)
    print("exec share top 5/10/20%:", top)
    print("top20 groups:",
          [(i, gc[i], round(gc[i] / steps, 2)) for i in order[:20]])
    fh = d["fhist"]
    live = sum(fh) - fh[0]
    sets = sum(bin(i).count("1") * n for i, n in enumerate(fh))
    print("live words/step", round(live / steps, 3),
          "bits set/live word", round(sets / live, 3))
    hist = {i: n for i, n in enumerate(fh) if n}
    print("f histogram (nonzero):",
          sorted(hist.items(), key=lambda x: -x[1])[:20])
    print("bitfreq/step", [round(x / steps, 2) for x in d["bitfreq"]])
    print(json.dumps({k: d[k] for k in ("evals", "changes", "act",
                                        "left_words")}))


if __name__ == "__main__":
    main()
