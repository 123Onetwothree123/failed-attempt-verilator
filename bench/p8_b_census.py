#!/usr/bin/env python3
"""Census per-group activation word edge counts and batching potential."""
import re
import sys
from collections import Counter

src = open(sys.argv[1]).read()
funcs = re.findall(r"void GsimModel::settle_c(\d+)\(\) \{(.*?)\n\}", src, re.S)
group = 0
hist = Counter()
direct = 0
batch = 0
batched_words = 0
for _, body in funcs:
    parts = re.split(r"\n    if \(f & 0x[0-9A-Fa-f]+\) \{", body)
    for p in parts[1:]:
        c = Counter(re.findall(r"active_\[(\d+)\] \|=", p))
        hist.update(c.values())
        for w, k in c.items():
            direct += 3 * k
            if k >= 3:
                batch += k + 4
                batched_words += 1
            else:
                batch += 3 * k
        group += 1
print("groups", group)
print("edges per target word hist (k: words):", sorted(hist.items()))
print("static op estimate: direct", direct, "batch", batch,
      "saving %.1f%%" % (100 * (direct - batch) / direct),
      "batched words", batched_words)
print("words with k>=3: %d (%.1f%%)" %
      (sum(v for k, v in hist.items() if k >= 3),
       100 * sum(v for k, v in hist.items() if k >= 3) / sum(hist.values())))
