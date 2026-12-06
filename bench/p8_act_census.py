#!/usr/bin/env python3
"""Census activation edges per group from a maskor model.cpp."""
import re
import sys

src = open(sys.argv[1]).read()
# Each chunk function contains active word tests.
funcs = re.findall(r"void GsimModel::settle_c(\d+)\(\) \{(.*?)\n\}", src, re.S)
groups = 0
edges = 0
words_hist = {}
same_hist = {}
max_words = 0
for _, body in funcs:
    # split at bit tests at 4-space indent
    parts = re.split(r"\n    if \(f & 0x[0-9A-Fa-f]+\) \{", body)
    for p in parts[1:]:
        groups += 1
        words = re.findall(r"active_\[(\d+)\] \|=", p)
        sames = re.findall(r"\bf \|= ", p)
        edges += len(words) + len(sames)
        nw = len(set(words))
        words_hist[nw] = words_hist.get(nw, 0) + 1
        same_hist[len(sames)] = same_hist.get(len(sames), 0) + 1
        max_words = max(max_words, nw)
print("groups parsed", groups)
print("edges (cross ORs + same f ORs)", edges, "avg", round(edges / groups, 2))
print("distinct target words per group hist", sorted(words_hist.items()))
print("same-word f-OR count hist", sorted(same_hist.items()))
print("max distinct target words", max_words)
