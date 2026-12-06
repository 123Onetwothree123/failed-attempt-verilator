# P16: RepCut-style replication-aided partitioning on NPC -- feasibility first

Date: 2026-12-06. Owner: P16 (subagent). Worktree `/home/abc/gsim-sv-proto-p16`,
branch `p16`, base `master` (`3a1f501`). Cores 11 and 14; builds under
`flock build.lock`, timings under `flock bench.lock` + `taskset -c 11`.
`wall/user >= 1.15` is discarded. Correctness must be bit-identical.

## 0. Question

The shipped MT model is 0.78x of T=1 on NPC: barrier 21.1%, parallel work
18.6%, cross-slice cache-line traffic + extra passes 59.8% (`MT-REPORT.md`
section 4.1). The synthetic 32-bank benchmark reaches 2.85x at T=4 with
`cross_fields = 0` (`SYNTH-MT.md`). So the mechanism works; NPC's dependence
graph does not.

RepCut (Wang & Beamer, ASPLOS'23) removes intra-cycle inter-partition
dependences by **replicating combinational logic**, leaving only register
(memory) traffic to cross the cycle barrier. If a combinational value is
needed by two partitions, both compute it; nothing is sent. Threads then need
one barrier per simulated cycle instead of one per settle pass, and one extra
global-update phase for registers.

Question: on NPC, how much combinational work must be replicated to remove all
intra-cycle cuts, and does that leave enough parallel work to beat T=1?

## 1. What RepCut actually is (read from the ASPLOS'23 paper)

- Registers and memories are split into a read (source) and write (sink) node.
  Only *combinational* logic is replicated; register values are shared and
  broadcast in a global-update phase. So cross-partition **register reads are
  free** -- they are read after the previous cycle's barrier.
- Partitioning is on an "intersection hypergraph": one vertex per sink cluster
  (reg write), one hyperedge per non-sink cluster, edge weight = cluster
  simulation weight, vertex weight = own weight + proportional share of
  ancestors. Partitions are disjoint after replication.
- Replication cost `sum_{e in cut} (|e|-1) * w(e)`. Reported cost is 0.27-3.81%
  on RocketChip / BOOM designs, and 10.95% on the smallest BOOM.
- Execution: per cycle, Evaluation (all partitions in parallel, no
  communication) -> barrier -> Global Update (copy reg writes to shared
  memory) -> barrier. Exactly one evaluation phase per cycle.
- Consequence that matters here: RepCut is a **full-cycle** simulator. Its
  partitions evaluate *all* their logic every cycle. It does not have GSIM's
  activity optimization, which evaluates only 17% of nodes per cycle
  (21,494 of 126,536 ops/cycle). That is a separate, potentially larger
  effect than replication, and it is measured here.

## 2. Cost model used for the feasibility measurement

Node-level, from `out/eir/npc.eir.json` + `out/eir/npc.groups.g192.json`:

- `ops(n)` = primitive ops in node `n`'s expression tree.
- Landmarks = reg nodes (next-state trees; 2,707), top-output nodes, and
  sinks. A partition owns a disjoint set of landmarks (register ownership).
- For a comb/mem_read node `n`, `mask(n)` = OR of the owner partition bits of
  every landmark reachable forward from `n` along value edges, **stopping at
  reg nodes** (a reg's value is shared, not a conduit). `mask(n)` is the set of
  partitions that must compute `n`.
- Replication factor `R = sum_n |mask(n)| * w(n) / sum_n w(n)` where `w(n)` is
  `ops(n)` static, or `ops(n) * active_rate(group(n))` activity-weighted.
  `R` is the total work multiplier; `R = 1` is no replication.
- `cross reads/cycle`: active reads of a node whose owner mask excludes the
  reader's partition (comb values -> replication; register leaves -> free).
- `cross change rate`: fraction of boundary (cut) comb values that change per
  cycle, from the group eval counts and the pair histogram.

The activity-weighted `R` is the honest one: it answers "when the design is
actually running, how much extra work do the replicas do". The static `R` is
what a full-cycle RepCut build would pay.

## 3. Gates

Two cost models, two gates, because RepCut proper and activity-aware RepCut
are different machines:

| variant | per-cycle work | gate |
|---|---|---|
| full-cycle RepCut (paper semantics) | `F * R / P` every cycle | must beat `A` = 21,494 ops/cycle of T=1 |
| activity-aware RepCut (replicate activity too) | `sum_active ops(n) * |mask(n)| / P` | must beat 21,494 ops/cycle |

- No-go if static or active replication factor > 3x.
- No-go if the best activity-aware predicted speedup (barrier included) is
  < 1.2x.
- If go, prototype P=2 only; stop if < 1.05x.

## 4. Work plan

1. `bench/p16_repcut_feasibility.py` (read-only): build the node graph, the
   landmark owner maps for P=2/4/8, the mask/replication computation, the
   per-slice active work, the boundary read and change statistics. Emit
   `bench/results/p16/feasibility.json` + a markdown table.
2. Regenerate the g192 full-image activity trace (count mode) for per-group
   eval counts: the committed `trace_summary_g192_full.json` only has
   min/mean/max, and the m1 trace binary is the old g320 grouping.
3. Gate. If go, P=2 prototype; otherwise write the negative result.
