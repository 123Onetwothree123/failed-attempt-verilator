# P16 status

Date: 2026-12-06. Branch `p16`, worktree `/home/abc/gsim-sv-proto-p16`, base
`master` `3a1f501`.

## State: complete, feasibility gate fired, no prototype

**Verdict: RepCut's premise holds on NPC (replication 0.06-0.41x at P=2-4,
cross traffic falls to 24.8 registers/cycle) but the design's activity is a
bursty wavefront that a static register partition cannot follow. Best static
partition: busiest slice 17.3 k ops/cycle at P=2, 14.7 k at P=4, 12.7 k at P=8
vs 21,494 T=1 -> work ceiling 1.24x / 1.46x / 1.69x. Predicted: 1.19x at P=2,
1.28x at P=4, 1.32x at P=8 with one barrier; 1.14x / 1.14x / 1.09x with two
barriers; 0.85x / 0.96x / 1.04x with two 477 ns in-model barriers. Paper-style
full-cycle RepCut: 0.33-0.89x. No prototype built (P=2 ceiling is below the
1.2x project gate and only 0.14x above the prototype gate).**

## Item ledger

| item | result | action |
|---|---|---|
| RepCut paper read | replication of comb only; registers shared; cost formula 2; 0.27-3.81% on RocketChip | model adopted |
| per-cycle activity trace | new measurement-only `--cycle-masks` emitter (140-line patch); 302.8 MB full image; default `model.cpp` sha still `da14bec0...`; golden trap/cycles | patch kept, not applied |
| register-ownership partition | 2,707 regs; 205 landmark groups; node-level and group-level cone closure | `bench/p16_repcut_feasibility.py` |
| replication factor | static 0.005-1.12, active 0.014-2.01 for P=2/4/8; best P=2 0.014, P=4 0.37 | gate >3x not hit |
| cross traffic | 0 comb cut reads after replication; 24.8 changed regs/cycle (0.9%); 43-word dirty bitmap | gate |
| per-cycle work | busiest slice 17.3 k (P=2), 14.7 k (P=4), 12.7 k (P=8) vs 21.5 k; exact-union balance + local search moves this <5% (<5% P=2/4, 11% P=8) | the binding limit |
| predicted speedup | 1.19x P=2, 1.28x P=4, 1.32x P=8 (1 barrier); 1.14x/1.14x/1.09x (2 barriers); <=1.0x at 2x477 ns | **stop** |
| full-cycle RepCut | 0.33x P=2, 0.53x P=4, 0.89x P=8; needs P>=16 to break even | negative |

## Artifacts

- `P16-PROGRAM.md`, `P16-REPORT.md`.
- `bench/p16_repcut_feasibility.py` (partition + replication, read-only),
  `bench/p16_cycle_work_node.py` (per-cycle slice work, node and group level),
  `bench/p16_cycle_work.py` (group-level only),
  `bench/p16_partition_search.py` (exact-union balance + local search).
- `bench/p16-cycle-mask.patch` (measurement-only codegen patch).
- `bench/results/p16/{feasibility,cycle_work_node,cycle_work,partition_search}.json`,
  `summary.md`.
- `out/p16/` (trace, models, binaries; gitignored).

## Next

Nothing on this line. The 32-bank synthetic benchmark already shows the MT
execution model scales when the active set is statically partitionable; NPC is
not. If the program revisits parallelism, the target must be a different
workload or a coarser execution model, not another partition of this graph.
