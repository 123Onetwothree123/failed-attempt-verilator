"""Run the Stage 1 optimizer pipeline on a v1 IR file.

  python3 -m gen.opt.run_opt --ir out/m2/npc.ir.json \
      --out out/opt/npc.ir.json --passes fold,simplify,cse,patterns,bits,dce

Without --passes, every registered pass runs in name order.  Census before and
after is printed (and optionally saved) so every pass table in STATUS.md is
reproducible.
"""

import argparse
import json

from . import census

from . import util
from . import pipeline as pass_mod


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--passes", default="")
    ap.add_argument("--census-out")
    ap.add_argument("--groups", action="store_true")
    ap.add_argument("--fixpoint", action="store_true")
    a = ap.parse_args(argv)

    d = util.load(a.ir)
    before = census.census(d, want_groups=a.groups)
    names = [x for x in a.passes.split(",") if x] or None
    if names:
        pass_mod.run(d, names)
    elif a.fixpoint:
        pass_mod.run_to_fixpoint(d, pass_mod.names())
    else:
        pass_mod.run(d)
    after = census.census(d, want_groups=a.groups)

    util.save(a.out, d)
    print("IR %s -> %s" % (a.ir, a.out))
    print("%-24s %12s %12s" % ("metric", "before", "after"))
    for k in ("ops", "materialized_nodes", "edges", "multi_use_values",
              "duplicate_instances", "dead_pure_ops"):
        print("%-24s %12s %12s" % (k, before.get(k), after.get(k)))
    if "cross_group_edges" in after:
        print("%-24s %12s %12s" % ("cross_group_edges",
                                    before.get("cross_group_edges"),
                                    after.get("cross_group_edges")))
    if a.census_out:
        with open(a.census_out, "w") as f:
            json.dump({"before": before, "after": after}, f,
                      indent=2, sort_keys=True)
            f.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
