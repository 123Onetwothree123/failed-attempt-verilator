# P16 report: RepCut-style replication-aided partitioning on NPC (negative)

Date: 2026-12-06. Owner: P16. Worktree `/home/abc/gsim-sv-proto-p16`, branch
`p16`, base `master` `3a1f501`. Status: **negative. Replication is affordable;
NPC's per-cycle activity is not partitionable. No prototype built.** See
section 7 for the gate arithmetic and section 8 for what would change it.

## 0. Answer

RepCut's premise holds on NPC: to remove every intra-cycle cross-partition
combinational value, a 2-way register-ownership split must recompute only
**6-41%** extra combinational work (3-27% static), and a 4-way split 11-108%.
The replication factor never approaches the 3x no-go gate. The cross-partition
register traffic that replaces the cut comb values is **24.8 changed registers
per cycle** (0.9% of the 2,707 registers), broadcast as a 43-word bitmap.

What kills it is *not* replication and *not* the barrier. It is that a static
partition cannot follow the activity wavefront. The partitions with the least
replication leave the busiest slice with **90-94%** of a T=1 cycle's work (one
slice owns almost everything). The partitions that do spread work still leave
it with **80% at P=2, 68% at P=4 and 59% at P=8**, because the duplicated cone
is active in every slice. The best static partition found
(P=8, exact-union balanced) does 12,738 ops/cycle in its busiest slice against
21,494 ops/cycle of T=1 work, i.e. a work-parallelism ceiling of **1.69x before
any synchronization**; at P=2 the ceiling is only 1.24x.

| model | P=2 | P=4 | P=8 | gate |
|---|---:|---:|---:|---|
| activity-aware RepCut, 1 barrier/cycle at the measured 98/250/420 ns | **1.19x** | **1.28x** | **1.32x** | P=2 < 1.2x |
| activity-aware RepCut, 2 barriers/cycle (paper Eval+GlobalUpdate) | 1.14x | 1.14x | 1.09x | |
| activity-aware RepCut, 1 barrier at the 477 ns in-model cost | 1.01x | 1.15x | 1.29x | |
| activity-aware RepCut, 2 barriers at the 477 ns in-model cost | 0.85x | 0.95x | 1.04x | |
| full-cycle RepCut (paper semantics: all logic, every cycle) | 0.33x | 0.53x | 0.89x | |

Predicted speedups are `2.578 us / (busiest_slice_ops x 0.120 ns + barriers)`
over the full 1,514,230-cycle image, with **zero** per-cycle serial cost: no
commit, no activity-word scan, no re-grouping overhead, perfect pinning, and no
cross-slice field traffic. Every omitted term is negative, so these are upper
bounds.

**No-go, no prototype.** The P=2 ceiling is 1.19x with everything free and a
98 ns barrier; the prototype stop rule is 1.05x. A prototype cannot clear it
with margin, and the best point anywhere in the design space (P=8, exact-union
balanced) reaches 1.32x only with a single 420 ns barrier and zero overhead.

## 1. What was measured

| item | value | source |
|---|---:|---|
| T=1 wall / cycles | 3.904 s / 1,514,230 | MT-REPORT; frozen P7 model |
| T=1 ns per cycle | 2.578 us | 3.904 / 1.514 M |
| active primitive ops/cycle (`A`) | 21,494 | cycle-mask trace, matches `trace_summary_g192_full.json` |
| static ops (`F`) | 126,536 | EIR stats |
| registers | 2,707 | EIR (`kind == reg`) |
| comb/mem_read nodes | 6,601 | EIR |
| groups (g192) | 795, of which 205 own a register | EIR group file |
| active groups/cycle | mean 135.5, p50 84, p90 317, p99 572 | cycle-mask trace |
| active ops/cycle | p50 12,656, p90 51,422, p99 94,211, max 104,329 | cycle-mask trace |
| reg commits / changes | 37,589,278 / 37,589,278 (24.8/cycle) | pass-profile `REGSTAT` |
| groups active every cycle | 8 (1.1% of ops) | cycle-mask trace |

The per-cycle activity trace is new: master's `--pass-profile` gives per-group
counts, but the per-cycle *set* of executed groups was only in the unmerged M1
instrumentation (and only for the old g320 grouping). I added a
measurement-only `--cycle-masks PATH` emitter (patch in
`bench/p16-cycle-mask.patch`, 140 lines) that writes, for every settle phase,
the 795-bit evaluated-group mask (100 bytes). Reverting the patch reproduces
`model.cpp` sha `da14bec0...`; the instrumented run is golden (`HIT GOOD TRAP`,
1,510,403 cycles, same PC). Trace: 302,846,016 B for the full image.

## 2. The model (RepCut applied to the EIR)

`bench/p16_repcut_feasibility.py`, `bench/p16_cycle_work_node.py`.

- **Landmarks** are register next-state trees (2,707) and the 6 sinks. A
  top-output alias with no consumer is assigned to the partition that already
  covers most of its cone. Registers are the state; their *values* are shared
  after the cycle barrier, so a register read is never replicated (this is
  RepCut's split of a register into a read source and a write sink).
- **`mask(n)`** for a combinational node `n` is the bitmask of partitions that
  own a landmark reachable forward from `n` along value edges. The forward walk
  stops at register nodes: a value crossing a register boundary crosses it in
  the next cycle, which the barrier already orders.
- **Replication** = `sum_n ops(n) x (popcount(mask(n)) - 1)`. A partition
  computes exactly the nodes whose mask contains it; its replica set is closed
  under ancestors by construction, so activity propagates inside the replica
  identically and no value crosses the partition boundary inside a cycle.
- **Per-cycle work.** Node `n` is taken active when its group was executed in
  the reference trace. That is exact for a replica: identical inputs give
  identical values and identical change-driven activation.
- **Group-level** replication (whole 192-op group bodies duplicated) is measured
  as well, because a first prototype would duplicate groups, not re-cluster the
  graph. Node level is the RepCut re-clustered model and the fairer one; the
  group-level numbers are inflated by up to 14.5% of `F` (the register
  next-state trees, which are never duplicated).
- **Barriers.** RepCut as published runs Eval -> barrier -> GlobalUpdate ->
  barrier. With double-buffered register files and a changed-register bitmap
  one barrier per cycle suffices (eval reads buffer `cur`, writes `nxt`,
  barrier, swap, apply the dirty-register bitmap). Both are reported.

Barrier cost uses the measured microbenchmark values from `MT-DESIGN.md`:
98 ns at T=2, 165 ns at T=3, extrapolated 220-250 ns at T=4, 420 ns at T=8,
plus the in-model 477 ns/call point from `MT-REPORT.md` as a pessimistic case.

## 3. Partitioning and replication (node level, the fair RepCut model)

Register-ownership splits of the 2,707 registers into P groups, balanced on
activity-weighted cone work. `greedy` = balance-first affinity greedy;
`contig` = contiguous register ids; `rr` = round-robin register index, which
maximises the spread of the activity wavefront over slices.

| P | partition | registers/slice | R static | R active | external reg reads/cyc | comb cut reads/cyc | mean imbalance |
|---|---|---:|---:|---:|---:|---:|---:|
| 2 | greedy | 34 / 2,673 | 0.005 | 0.014 | 88 | 0 | 1.12 |
| 2 | contig | 1,530 / 1,177 | 0.105 | 0.195 | 1,031 | 0 | 1.33 |
| 2 | rr | 1,354 / 1,353 | 0.218 | 0.278 | 1,635 | 0 | 1.29 |
| 4 | greedy | 34 / 2,670 / 2 / 1 | 0.306 | 0.523 | 2,636 | 0 | 1.25 |
| 4 | contig | 544 / 986 / 693 / 484 | 0.223 | 0.420 | 2,021 | 0 | 2.15 |
| 4 | rr | 677 / 677 / 677 / 676 | 0.537 | 0.710 | 4,237 | 0 | — |
| 8 | greedy | 34 / 2,668 / 2 / 1 / 1 / 1 / 0 / 0 | 0.731 | 1.328 | 6,064 | 0 | 1.73 |
| 8 | contig | 238 / 306 / 661 / 325 / 325 / 368 / 121 / 363 | 0.400 | 0.789 | 3,562 | 0 | 3.21 |
| 8 | rr | 339 x 6, 338 x 2 | 1.119 | 1.507 | 8,938 | 0 | — |

`comb cut reads/cyc` is 0 for every partition by construction: that is the
sanity check that the replica closure is complete. The external register reads
are **not** a synchronization cost in RepCut; they are reads of the shared
register file after the barrier.

Two things to note:

- **Replication is cheap and falls out almost free at P=2.** The low-replication
  greedy finds that NPC is essentially a feed-forward pipeline: only 1.4% of
  active combinational work has landmarks in both halves. This confirms
  RepCut's premise on this design.
- **The cheap partition has no parallelism.** That 2-way greedy gives 34
  registers to one slice and 2,673 to the other; its busiest slice does 90% of
  the median cycle's work. The partitions that spread work (rr, contig) pay
  20-150% replication, and even they do not get the busiest slice below 26-40%
  of the cycle.

## 4. Per-cycle work frontier (the decisive measurement)

Full-image trace, per cycle `max_p work_p` compared with `sum_p work_p`:

| P | partition | R active | busiest slice ops/cyc | max/total p50 | p90 | mean | ideal (total/P) | speedup 1 bar | 2 bar |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | — | 0.00 | 21,410 | 1.00 | 1.00 | 1.00 | 21,410 | 1.00 | 1.00 |
| 2 | greedy (node) | 0.06 | 17,613 | 0.90 | 0.94 | 0.77 | 10,705 | **1.17** | 1.12 |
| 2 | contig (node) | 0.15 | 17,724 | 0.61 | 0.81 | 0.72 | 10,705 | 1.16 | 1.11 |
| 2 | rr (node) | 0.28 | 18,495 | 0.52 | 0.78 | 0.67 | 10,705 | 1.11 | 1.07 |
| 2 | greedy (group) | 0.12 | 17,710 | 0.75 | 0.80 | 0.73 | 10,705 | 1.16 | 1.11 |
| 2 | rr (group) | 0.41 | 19,734 | 0.51 | 0.76 | 0.65 | 10,705 | 1.05 | 1.01 |
| 4 | greedy (group) | 0.37 | 14,381 | 0.41 | 0.57 | 0.49 | 5,353 | 1.30 | 1.16 |
| 4 | contig (node) | 0.33 | 15,563 | 0.36 | 0.71 | 0.54 | 5,353 | 1.22 | 1.09 |
| 4 | rr (node) | 0.71 | 16,190 | 0.27 | 0.59 | 0.44 | 5,353 | 1.18 | 1.06 |
| 4 | rr (group) | 1.08 | 18,364 | 0.27 | 0.55 | 0.41 | 5,353 | 1.05 | 0.95 |
| 8 | exact-union + LS (active) | 0.44 | **12,738** | — | — | — | 2,676 | **1.32** | 1.09 |
| 8 | contig (node) | 0.66 | 14,416 | 0.25 | 0.57 | 0.40 | 2,676 | 1.20 | 1.00 |
| 8 | rr (node) | 1.51 | 15,094 | 0.14 | 0.43 | 0.28 | 2,676 | 1.16 | 0.97 |
| 8 | contig (group) | 1.42 | 15,556 | 0.17 | 0.46 | 0.30 | 2,676 | 1.13 | 0.95 |
| 8 | rr (group) | 2.01 | 16,605 | 0.14 | 0.39 | 0.26 | 2,676 | 1.07 | 0.91 |

`speedup 1 bar` = `2.578 / (busiest x 0.120 ns + 98/250/420 ns for P=2/4/8)`;
`2 bar` doubles the barrier. `p50`/`p90` are the per-cycle share of the busiest
slice; `mean` is the mean of that share over cycles.

Readings:

1. **The wall is the burst cycles, not the median.** Round-robin at P=8 has
   `p50 = 0.14` against an ideal 0.125: the median cycle is balanced within
   12%. But the mean share is 0.28 and the mean-of-max is 15,094 ops against a
   mean total of 21,494 - the p99 cycles (94 k ops, 636 active groups, nearly
   the whole design) dominate the sum. Those bursts are exactly when the
   whole machine is active, and no static partition can hand them out evenly.
2. **Low replication and balance are mutually exclusive here.** The Pareto
   front is 17.3-17.9 k busiest-slice ops at P=2, 14.7 k at P=4 and 12.7 k at
   P=8, while replication rises 0.00 -> 0.21 -> 0.44. Each extra pair of
   threads buys about 2.5 k ops of the 21.5 k cycle, i.e. diminishing returns
   of roughly 1/2, 1/3, 1/4 of the ideal.
3. **The gap to the oracle is static imbalance, not synchronization.** A
   dynamic per-cycle split (impossible without migrating state) would give
   2.9x at P=4 with one 250 ns barrier. The static partition gets 1.28x. The
   missing factor is the wavefront.

### 4.1 Is the frontier a partitioner artifact?

The greedy in section 4 tracks an approximate load. `bench/p16_partition_search.py`
re-partitions with the *exact* union work of each replica set (static or
activity-weighted) and then runs a local search that moves landmark groups
whenever it lowers the maximum. Judged on the full trace:

| P | objective | R static | busiest slice ops/cyc | per-slice mean | x 1 bar | x 2 bar |
|---:|---|---:|---:|---|---:|---:|
| 2 | static | 0.005 | 17,264 | 9,531 / 12,099 | 1.19 | 1.14 |
| 2 | active | 0.087 | 17,945 | 12,743 / 11,805 | 1.15 | 1.10 |
| 4 | static | 0.120 | 15,920 | 847 / 10,555 / 4,878 / 9,529 | 1.19 | 1.07 |
| 4 | active | 0.214 | 14,671 | 6,156 / 10,060 / 8,218 / 4,642 | 1.28 | 1.14 |
| 8 | static | 0.120 | 15,920 (uses 4 slices) | — | — | — |
| 8 | active | 0.439 | **12,738** | 4,639 / 3,550 / 3,083 / 3,303 / 4,541 / 5,705 / 9,529 / 723 | 1.32 | 1.09 |

The exact-union partitioner and local search move the frontier by under 5% at
P=2/P=4 and 11% at P=8. The limit is structural, not a weak heuristic: the
remaining imbalance is the duplicated cone (active in every slice) plus burst
cycles, and both grow with P as fast as the split does. Note the P=8 point is
the only one above 1.3x and it pays the T=8 barrier (420 ns); its two-barrier
value is 1.09x.

## 5. Why paper-style RepCut is much worse on GSIM

RepCut as published is a *full-cycle* simulator: every partition evaluates all
of its logic every cycle. NPC's activity optimization evaluates 17% of the
static ops per cycle (21,494 / 126,536). Giving that up costs 5.9x of work
before any partitioning, and replication makes it more:

| P | R static (best) | work/slice = F(1+R)/P | 1 barrier | 2 barriers |
|---:|---:|---:|---:|---:|
| 2 | 0.005 | 63,523 | 0.33x | 0.33x |
| 4 | 0.223 | 38,663 | 0.53x | 0.50x |
| 8 | 0.310 | 20,705 | 0.89x | 0.78x |
| 16 (extrapolated, R 0.31) | 0.31 | 10,349 | 1.55x @420 ns | 1.26x @420 ns |

So the published algorithm would need 16 threads to break even and 24 to
reach about 1.6x on this codebase (extrapolating the T=8 barrier). The activity-aware extension (replicate activation propagation, not
just values) is what section 4 measures, and it is the only version that is
even close.

**On the prompt's optimistic "snapshot + validate + repair" variant:** it is
not viable for this design. Reading a previous-cycle snapshot of an external
*combinational* value is stale every cycle such a value changes, so mismatch is
the normal case, not the exception: 142 cross-field changes per phase at T=4
K=32 and 117 at T=2 (3.8-5.3% of the cross fields per cycle, above the 5%
gate). Repair would run every cycle, i.e. the multi-pass barrier scheme that
already measures 0.78x. RepCut avoids this by making the value *local* instead
of validating it; no validation or repair is needed, which is why section 4 has
no mismatch term.

## 6. Cross-traffic accounting

| traffic | per cycle | note |
|---|---:|---|
| changed registers (RepCut's only cross-slice value traffic) | 24.8 (0.9% of 2,707) | `REGSTAT changes / cycles` |
| dirty-register bitmap | 43 words (2,707 bits) | broadcast at the barrier |
| cross-group field changes, pre-replication, T=2 contiguous | 117 (5.3% of 2,189) | `partition_fields_g192.json` |
| cross-group field changes, pre-replication, T=4 K=32 | 142 (3.8% of 3,695) | same |
| cross-slice field cache-line traffic in the shipped MT build | 59.8% of wall | `MT-REPORT.md` 4.1 |

RepCut converts the last three rows into the first two. That is the real win of
the scheme, and it is large: the 59.8% cross-slice cost of the barrier build
disappears. It is still not enough, because the 18.6% work term only falls to
~14% (1.28x) and the barrier remains.

## 7. Gate

Prompt gates:

- **replication factor > 3x -> no-go.** Not hit: 0.06-2.01 active across all
  P and all partitions; the best partitions are 0.06-0.37.
- **cross change > 5%/cycle -> no-go.** Pre-replication fields are at
  3.8-5.3%/cycle, i.e. at the gate. Under RepCut this traffic does not exist
  (it is replaced by 0.9%/cycle of register changes), so the gate does not
  apply to RepCut; it applies to the snapshot/repair variant, which is dead for
  the reason in section 5.
- **predicted upper bound < 1.2x -> stop.** **Hit at P=2**: 1.19x with a single
  98 ns barrier and zero serial overhead, 1.14x with two barriers, 1.01x with
  one 477 ns in-model barrier and 0.85x with two. The prototype stop rule is
  1.05x at P=2.
- **P=2 prototype < 1.05x -> stop.** Not run, by the row above.

The best point in the whole space is P=4 with group-level replication at 1.30x
(one 250 ns barrier, no serial cost). It is 1.16x with two barriers, 1.17x with
one 477 ns in-model barrier and I did not prototype it: it needs four threads to
reach a 30% ceiling that shrinks to 16% under the barrier model this project
actually measured, and the P=2-first rule caps the program at 1.17x.

## 8. What would change the answer

1. **A design whose active set is a small constant fraction spread uniformly
   over the graph.** The 32-bank synthetic benchmark is exactly that and
   already scales 2.85x at T=4 (`SYNTH-MT.md`). RepCut would help there too, but
   it does not need help.
2. **A larger per-cycle budget** (bigger design, or a T=1 model 3-4x slower per
   cycle, e.g. before the activity optimization). Then 2 barriers at 100-400 ns
   stop mattering and static imbalance is the only limit. On NPC the T=1 cycle
   is already only 2.578 us and 21.5 k ops, and synchronization is 8-30% of it.
3. **A partitioner that tracks the burst cycles.** The measured frontier is
   flat because the cone-overlap/replication trade-off is flat, not because the
   greedy is weak; a KaHyPar run on the intersection hypergraph (RepCut's own
   partitioner) would move the frontier by tens of percent at most. It would
   not move the 12,738 ops/cycle floor (P=8) enough to reach 1.5x at a
   two-barrier cost.

## 9. Reproduce

```sh
# per-cycle evaluated-group masks (measurement only; patch not applied here)
git apply bench/p16-cycle-mask.patch
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --out out/p16/model_cm \
  --dirty-regs --activation maskor --lazy-pre --commit-changed \
  --pass-profile --cycle-masks out/p16/cmask.bin
clang++ -O3 -std=c++17 -I out/p16/model_cm out/p16/model_cm/model.cpp \
  bench/npc_main.cpp -o out/p16/npc_cm
taskset -c 11 ./out/p16/npc_cm <image> 2000000   # 302,846,016 B trace
git checkout gen/eir/codegen.py

# node-level replication and the register-ownership partition
python3 bench/p16_repcut_feasibility.py
# per-cycle slice work (activity-aware RepCut upper bound)
python3 bench/p16_cycle_work_node.py --level both
python3 bench/p16_cycle_work.py            # group-level only variant
python3 bench/p16_partition_search.py      # exact-union balance + local search
```

Artifacts: `bench/results/p16/feasibility.json`,
`bench/results/p16/cycle_work_node.json`,
`bench/results/p16/partition_search.json`, `bench/results/p16/summary.md`,
`bench/p16-cycle-mask.patch`. The 300 MB trace and generated models are under
`out/p16/` (gitignored).

## 10. Conclusion

RepCut removes the cost that actually dominates the shipped MT build: the
2,189-3,695 cross-slice fields and their cache-line traffic. Replication is
cheap here (0.06-0.41x at P=2-4) and the replacement traffic is 25 registers per
cycle. But NPC's activity is a bursty wavefront, and a static register
partition leaves the busiest slice with 49-90% of the cycle's work, so the
work-parallelism ceiling is 1.3-1.5x and synchronization takes 8-30% of the
cycle. **RepCut is not worth pursuing on NPC; the design's parallelism is
temporal, not spatial.** The negative is consistent with every measured
partition scheme on this image (0.78x barrier MT, 1.20x replay, 0.36x bitmap)
and with the 32-bank synthetic positive, which differs precisely in having a
uniform, statically partitionable active set.
