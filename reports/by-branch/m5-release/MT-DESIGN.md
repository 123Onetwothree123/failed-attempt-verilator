# MT design: measurements and final negative result

Date: 2026-12-05/06. Owner: M1. Worktree `/home/abc/gsim-sv-proto-m1`, branch
`m1-design`, base `47c82eb`. **Final status: MT is a negative result; T=1 is
retained (section 0.6).** Scope: measurement and design only; no parallel model
code. Inputs are the frozen Stage 2 code point
(`out/eir/npc.eir.json` sha `6da3283d...`, `npc.groups.g320.json` sha
`c152102b...`) and the frozen T=1 model regenerated from them (source sha
`b8889a79...`).

**Final result (clang 23 + P7, section 0; 2026-12-06).** The MT design is a
**negative result**. T=1 is **3.902 s** (3.899/3.902/3.913, model sha
`da14bec0...`); the best T=2 run is the nearly-unsplit skew map at **5.024 s
(0.777x)**, the bitmap defer build is **11.640 s (0.335x)**, and the best
plain-field case is **9.825 s (0.397x)**. K=64 is unchanged (2.30 s
work+barrier before cross traffic), but the measured barrier (477 ns,
3.17/cycle = 2.29 s over the full image) and the cross-slice field cache-line
traffic dominate: removing the field atomics saves only 9.6%, and the pending
bitmap does not recover the wall. The static T=4 floor (work 1.434 + barrier
0.817 + serial 0.058 = 2.305 s) is already above G2 (2.17 s), and no T=2 point
reaches the 1.15x gate. **Keep T=1; MT is stopped.** The measured and derived
tables are consolidated in section 0.6; the published T=4 owner is
`owner_map_t4_k64_widefix.json`.

**Historical (g320, superseded by section 0).** Option A is dead by construction (90 dependency levels, 90-115
barriers per settle phase even after wave merging). Option C has no
parallelism (one weakly connected component). The contiguous slice design is
1.20x at T=4 raw / 1.32x with the empty pre settle elided, but it leaves a
slice idle in 76% of cycles. **Block-cyclic ownership fixes that**: 32 runs
round-robin over 4 slices gives **1.51x raw / 1.70x pre-elided** (4.04 s /
3.60 s), the best measured scheme. Stratified word round-robin reaches 1.34x
raw; the hot-cone grouping is the worst (1.14x). G3 is comfortably met (GSIM
3.60-4.04 s vs Verilator T=4 7.01 s); G2 (3.40 s) is close but not guaranteed
because the cross-slice cache-line cost is not in the model. The historical
g320 recommendation was block-cyclic K=32 at T=4, K=4 at T=2, K=32 at T=8;
it is superseded by the measured negative result in section 0.6.

The frozen T=1 model is exactly one settle pass: every recorded activation
targets a later group and no active bit is ever left over (0/203,827 pre and
post settle calls on the 200 k prefix; 0/1,514,230 on the full image). The
pre-edge settle evaluates 3.3e-5 of all ops; the post-edge settle is 99.997%.

## 0. Current baseline: maskor + g192 (2026-12-06)

This section supersedes the g320/6.111 s study in sections 1-13. The default is
`--activation maskor` + `--groups npc.groups.g192.json --cap 192`. The g192
artifact is sha `2b112c92...` (795 groups, 100 activity words). The current
T=1 clang+P7 model is sha `da14bec0...` and runs in **3.902 s** (section 0.2);
the pre-P7 Stage 4b baseline was 5.024 s (core 6; same-day core-3 5.019 s).
The Stage 4b g192 model was byte-identical to this tree before P7 (sha
`3fb68096...`), and the 200 k prefix is golden.

### 0.1 Model and profile

| metric | g320 (old) | g192 (current) |
|---|---:|---:|
| groups / activity words | 518 / 65 | **795 / 100** |
| value edges (unique group pairs) | 3,105 | **4,356** |
| levels / max level width / max level ops | 90 / 24 / 6,680 | **91 / 26 / 4,352** |
| weakly connected components | 1 | **2 (794 + 1)** |
| max fanout / max fanin | 159 (g135) / 26 (g45) | **161 (g198) / 36 (g656)** |
| static longest chain | 90 groups / 23,565 ops | 91 / 15,454 ops |
| A (profile ops/cycle) | 25,082 | **21,494** (Stage 4b 21,549.8) |
| active groups/cycle | 103.4 | **136.2** (Stage 4b 136.5) |
| cross-group activation records/cycle | 215.6 | **271.3** |
| cross-group (field, consumer) pairs | 12,346 | **14,593** |
| fields with cross-group readers | 4,321 | **5,191** |
| cross-group field reads | 23,092 | **24,553** |
| reg / input activation edges | 1,314 / 147 | **1,687 / 184** |

Settle structure on the full image: **1 pass for 100% of pre and post settle
calls**, 0 leftover bits, 0 reverse activations; pre-edge 0.003% of ops,
post-edge 99.997%. The full-image trace has 32,547,214,092 ops over 1,514,230
steps = 21,494.2 ops/cycle.

The profile model (`--activation maskor --profile-mt full`) records an edge
only when `_t = (new != old)` is 1 in the maskor path. Verification: a branch
model (`--activation branch --profile-mt full`, same g192) and the maskor model
produce **identical per-settle counters and activation histograms** on the
200 k prefix: cycles, phase, `n_edges`, `n_eval`, `n_left`, `ops_eval`,
`eval_count` and `pair_count` all identical (`compare_traces.py`, PASS; the
maskor trace is full mode, the branch trace count mode, and the shared
counters match). The maskor activation semantics therefore
match the branch path exactly.

### 0.2 Compiler baseline and calibration

| build | wall s | notes |
|---|---:|---|
| GCC 16 `-O3`, g192+maskor | 5.063 (same-day 5.019) | `.text` 1,457,185 B |
| clang 23 `-O3`, g192+maskor, no P7 | 4.583 (same-day 4.503) | `.text` 1,040,743 B |
| **clang 23 + P7 flags** | **3.902** | 3.899/3.902/3.913; user 3.848-3.849; `wall/user` 1.014; `.text` 1,071,733 B; model sha `da14bec0...` |

P7 flags: `--dirty-regs --activation=maskor --lazy-pre --commit-changed`,
g192. `--lazy-pre` runs the pre settle only on the 1.9% of steps with an input
change; `--commit-changed` reduces the commit candidates from 582.8 to 24.1
per step. The P7 model source is byte-identical to the P7 gate model
(`da14bec0...`), and the 200 k prefix is golden.

Activity semantics are unchanged: a P7 profile model
(`--lazy-pre --commit-changed --profile-mt full`) and the pre-P7 maskor trace
have **identical** cycles, phase, `n_edges`, `n_eval`, `n_left`, `ops_eval`,
`eval_count` and `pair_count` (`compare_traces.py`, PASS). The profile model
forces the pre settle on (to keep two records per cycle); because lazy-pre only
skips an empty pre settle, the post trace is identical.

Calibration to the 3.902 s T=1 wall: `OP_NS = 0.1181 ns/op`,
`PRE_NS = 2 ns/step` (1.9% of 101 ns), `COMMIT_NS = 36 ns/step`, so
`SERIAL_NS = 38 ns/step`; total ops 32,547,214,092. The fit is
`1.51423e6*38/1e9 + 32.547e9*0.1181 = 3.902 s`, error < 0.1%. Barrier T=4
(clang, cores 3,4,5,8, 3-run median): **222 ns** (0 work), 624 ns (250 dummy
ops). Cross-slice traffic is measured below.

### 0.3 Block-cyclic rescan under clang + P7 (T=4)

20 k sampled cycles. `P7 pre` is the P7 prediction with the empty pre settle
elided (the correct P7 baseline; lazy-pre removes the 1.9% pre). `barrier s` is
the post-pass barrier alone (`post passes × 1.514M × 222 ns`).

| partition | passes 1/2/3/4/5/6/7+ | cross/phase | work | max/mean | post passes | barrier s | P7 pre s | speedup | raw s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| K=16 | 1197/8954/6886/2342/599/19/3 | 160 | 9,693 | 1.64 | 2.613 | 0.878 | 2.67 | 1.72x | 3.01 |
| K=32 | 1425/8726/6897/1873/456/435/188 | 168 | 8,338 | 1.31 | 2.664 | 0.896 | 2.44 | 1.88x | 2.78 |
| K=48 | 1356/9202/5270/1733/1267/995/177 | 166 | 10,769 | 1.59 | 2.806 | 0.943 | 2.92 | 1.57x | 3.26 |
| **K=64** | **2226/10344/5105/1363/883/68/11** | **175** | **8,017** | **1.30** | **2.429** | **0.817** | **2.30** | **1.99x** | **2.64** |
| K=96 | 3270/8884/3068/663/1831/1539/745 | 170 | 9,660 | 1.36 | 2.841 | 0.955 | 2.74 | 1.67x | 3.08 |
| stratified | 3337/7590/4104/2900/1124/833/112 | 182 | 9,595 | 1.32 | 2.694 | 0.906 | 2.68 | 1.71x | 3.02 |
| contiguous active_bal | 976/12470/6554 | 109 | 13,224 | 1.86 | 2.279 | 0.766 | 3.19 | 1.44x | 3.52 |
| **K=64 widefix** | 1084/11696/5183/1146/817/63/11 | 178 | 8,735 | 1.35 | 2.457 | 0.826 | 2.44 | 1.88x | 2.78 |

**K = 64 is unchanged.** It is the best in the P7/clang scan (2.30 s pre,
1.99x); K=32 is second (2.44 s, 1.88x); K=96 loses to the pass explosion
(2.74 s). The widefix costs 0.14 s (2.44 s, 1.88x) because moving four groups
perturbs the block-cyclic balance, but it removes both wide-field atomics.

Barrier + pass budget: K=64 post passes 2.429/step × 1.514M × 222 ns =
**0.817 s** (35% of the 2.30 s base). K=32 0.896 s, K=16 0.878 s, K=96 0.955 s.
The old 1.8x target (G2, 4.583/1.8 = **2.546 s**; withdrawn, see section 0.6)
is met by the base K=64 (2.30 s) and the widefix (2.44 s) before cross-slice
traffic; the 1.98x point
(4.583/1.98 = **2.315 s**) is met by the base K=64 (2.30 s) but not the
widefix (2.44 s). A 2.10 s target is not met even before cross traffic, since
work (1.434 s) + barrier (0.817 s) already exceed it. The barrier alone is
0.82-0.96 s, so it consumes most of the 2.55 s 1.8x budget.

### 0.4 Owner map: K=64 unchanged, widefix published

- K remains 64: 64 contiguous runs of 12-13 groups, run r -> slice r%4
  (slice counts 199/199/199/198 on the base map). Base:
  `bench/results/mt/owner_map_t4_k64.json`; widefix:
  `bench/results/mt/owner_map_t4_k64_widefix.json` / `.txt`.
- Widefix moves 4 groups: 55->2, 668->2, 144->2, 726->1. Both wide fields
  (1017-bit field 299: writer 26, readers 29/30/33/55/136/144/668/676;
  138-bit field 1461: writer 121, reader 726) become intra-slice. After the
  moves: slice group counts 198/199/201/197 (max deviation 1.13%), static ops
  31,543/31,669/31,771/31,553 (max deviation 0.43%). Cross fields: 3,835
  (3,810 class-0 + 25 class-1); **zero wide cross fields**.
- Cost: base K=64 pre 2.30 s vs widefix 2.44 s (+0.14 s) due to the partition
  perturbation; this is the price of removing the two libatomic wide fields.
  The reference T=4 owner is `owner_map_t4_k64_widefix.json` (top-level
  `owner`), also in `bench/mt/partitions.json`; T=4 is not deployed after the
  negative result in section 0.6.
- Class-1 warning: 25 cross class-1 fields, 13.98 M / 410.8 M (3.4%) of pair
  activations; the top two are 66-bit fields (writer 36 -> 15 readers,
  5.95 M; writer 35 -> 15 readers, 5.76 M). They are 16-byte atomics; if
  libstdc++ does not use `cmpxchg16b` these hot two will serialize. They are
  not wide enough for the 1017-bit risk but are worth checking in M2.

### 0.5 Cross-slice edge cost and corrected T=4 (clang real layout)

`cross_edge_real.cpp`, clang 23, cores 3,4,5,8, 5 reps median, 20 k-phase
schedule from the K=64 owner map, `inbox[4][4][104]` + `fields[5201]`:

| mode | us/phase |
|---|---:|
| barrier only | 0.314 |
| barrier + inbox drain | 1.154 |
| barrier + drain + edge | **2.102** |

Extra over the barrier: **1.787 us/phase** (edge 0.948, drain 0.839); an
optimized dirty-word drain (33 active words instead of 160) costs 0.171 us,
so edge+opt = 1.119 us/phase. Trace line stats: 174.7 edges/phase, 44.7
distinct field lines (p50 21, p90 80, p99 320, max 388; 628 static lines),
32.6 distinct target words, 50.2 producer-target words.

Corrected T=4 (add the edge/drain cost to the P7 pre-elided base):

| case | extra s | K=64 base | speedup | widefix | speedup | G2 2.546 |
|---|---:|---:|---:|---:|---:|---|
| full drain (1.787 us) | +2.706 | 5.011 | 0.91x | 5.149 | 0.89x | no |
| opt drain (1.119 us) | +1.694 | 3.999 | 1.15x | 4.137 | 1.11x | no |
| edge only (0.948 us) | +1.435 | 3.740 | 1.23x | 3.878 | 1.18x | no |

**The P7 flags reduce the serial part but do not change the decoding: the
cross-slice traffic dominates.** Without it, K=64 meets the old G2 (2.30 s <
2.546 s); with the measured clang traffic it is 3.74-5.01 s, below the
single-thread baseline. G2 is withdrawn; under the revised 1.15x gate the
question is whether the bitmap can cut the cross cost (section 0.6). The
barrier alone is 0.82 s; the edge+drain is 1.79 us/phase (2.7 s), larger than
the 1.43 s of active work. The widefix owner is published for reference.

### 0.6 Final result: MT is not viable

This section is the citable summary: baseline, M1 measurements, K scan, owner
map, bitmap experiment, cost decomposition and the final negative conclusion.
It supersedes the earlier predicted Pareto; the measured full-run numbers are
authoritative.

#### 0.6.1 Baseline and measurement sources

| item | value | source |
|---|---:|---|
| T=1 clang 23 + P7 | **3.902 s** (3.899/3.902/3.913) | `out/mt/g192_p7_clang_t1.{1,2,3}` |
| T=1 user / wall-user | 3.848 s / 1.014 | same |
| T=1 model source sha | `da14bec0...` | P7 gate model |
| T=1 GCC 16 / clang non-P7 | 5.063 / 4.583 s | P6/P7 reports |
| T=2 atomic K=64 | **10.871 s (0.359x)** | M2 `STATUS.md`, poll, golden |
| T=2 bitmap defer | **11.640 s (0.335x)** | M2 `STATUS.md`, 3 runs, golden |
| T=2 plain-field | **9.825 s (0.397x)** | M2 `STATUS.md`; no field atomics |
| T=2 best (skew) | **5.024 s (0.777x)** | M2 `STATUS.md`; 26 fields |
| barrier | **477 ns/call, 3.17/cycle** | M2: 1,290,292 calls = 617.5 ms on the 1.52 s prefix (40%); full-image 2.29 s (21%) |

M2 did not attempt T=4, T=8 or PGO after the T=2 result; there is no T=4
measurement. All T=2 full runs are golden (UART/checksum/halt/cycles).

#### 0.6.2 K scan and owner map

The clang+P7 rescan keeps **K=64** (64 runs of 12-13 groups, run r -> slice
r%4): base **2.305 s** pre-elided (1.99x), 2.429 post passes, barrier 0.817 s,
work 1.434 s, serial 0.058 s. K=32 is 2.44 s, K=16 2.67 s, K=96 2.74 s.
The widefix owner moves groups 55/668/144 -> 2 and 726 -> 1; both wide fields
(1017-bit field 299 and 138-bit field 1461) become intra-slice, at a cost of
+0.14 s (2.443 s). Final file: `bench/results/mt/owner_map_t4_k64_widefix.json`
(795 entries, top-level `owner`); `bench/mt/partitions.json` T=4 points to it.
The base K=64 is 0.13-0.14 s faster but keeps two wide atomics.

The K scan is a model result, not a measured MT run; it establishes the
work+barrier floor used in 0.6.5. M2's actual T=2 builds use the K=64 owner.

#### 0.6.3 Measured T=2 Pareto

M2 measured the full image for four owner maps (clang, golden for every point):

| owner map | cross fields | cross pairs | full wall | vs T=1 |
|---|---:|---:|---:|---:|
| skew: one group in slice 1 | 26 | 51 | **5.024 s** | **0.777x** |
| tail 50: last 50 groups in slice 1 | 447 | 3,254 | 6.518 s | 0.599x |
| contiguous halves | 2,172 | 16,379 | 9.044 s | 0.431x |
| M1 K=64 | 2,810 | 17,851 | 10.871 s | 0.359x |

The best T=2 point is the nearly-unsplit skew at **0.777x**, still 28% slower
than T=1. No partition reaches 1.05x, let alone 1.15x. The skew is effectively
serial (one group in slice 1), so its result is the no-parallel-gain limit: the
barrier and cross-field traffic cost more than the ~5% work reduction.

The earlier per-field model was too optimistic for this map. Calibrated at
3.029 ms/field on K=64, it predicts 3.93 s (0.99x) for the 26-field skew; the
measured full run is 5.024 s (0.777x). The 26 fields are the hottest/wide
fields (the 1017-bit field and the two hot 66-bit class-1 fields), so a
per-field average is not transferable across partitions. The measured full-run
Pareto above is authoritative.

#### 0.6.4 Cost decomposition

K=64 atomic, 10.871 s, using the 477 ns barrier and the model's slowest-slice
work (11,285 ops/cycle = 2.018 s):

| component | seconds | share |
|---|---:|---:|
| barrier (3.17/cycle x 477 ns) | 2.290 | 21.1% |
| active work (slowest slice, model) | 2.018 | 18.6% |
| serial (pre/commit) | 0.058 | 0.5% |
| cross-slice field cache-line traffic + extra pass cost | **6.506** | **59.8%** |

The barrier is 40% of the 1.52 s prefix (617.5 ms / 1,290,292 calls), but 21%
of the full 10.871 s run. The dominant term is the cross-slice field traffic,
not the barrier and not the RMW.

Evidence that the RMW is not the main cost:

- plain-field (no field atomics) is **9.825 s**, only **9.6%** faster than
  10.871 s; the atomics are ~1.05 s.
- bitmap defer removes the per-word inbox RMW but is **11.640 s (0.335x)**
  (runs 11.681/11.617/11.641), about 7% worse than the 10.871 s atomic build;
  the pending stores/loads add ~0.77 s and the field cache-line traffic
  remains.
- `is_lock_free`: `atomic<uint64_t>` is lock-free; `atomic<gs_u128>` and
  `atomic<W3/W4/W16>` are not (libatomic). Disabling non-class-0 atomics was
  neutral on K=64, so the wide/class-1 atomics are not the measured bottleneck.

The skew decomposition is even more direct: work 3.645 s, barrier 0.740 s
(1.02 passes/cycle), serial 0.058 s, cross traffic 0.581 s = 5.024 s. The 26
hot fields cost ~22 ms/field, not 3.029 ms/field; the nearly-serial split
still loses because the barrier alone (0.74 s) is larger than the 0.2 s work
saving.

#### 0.6.5 Static G2/T=4 proof

The T=4 K=64 floor is **2.305 s** = work 1.434 s + barrier 0.817 s + serial
0.058 s, before any cross-slice traffic. G2 is 1.8x = **2.167 s**. Therefore
**T=4 cannot meet G2 even with zero cross traffic**; the static floor alone is
0.138 s above the gate. This is the formal end of the G2/T=4 path.

The structural scan agrees: of 18,429 contiguous T=4 triples, 3,332 have
static active-ops balance < 1.5, but only 6 have cross fields < 500. The
minimum cross at balance < 1.5 is **1,421** (cuts 8/200/584); the minimum
balance at cross < 500 is **3.56** (cuts 8/24/40, 450 fields). There is no
partition with cross < 500 and balance < 1.5, so the low-cross/high-balance
corner that a 1.8x design would need does not exist.

#### 0.6.6 Bitmap cost sensitivity: what would have been needed

The atomic cost is 3.029 ms per cross field (calibrated on the measured K=64
point). For the 1.15x gate (3.393 s), the model required:

| target | T=2 k threshold | reduction | T=4 k threshold | reduction |
|---|---:|---:|---:|---:|
| 1.15x | 0.518 ms/field | **5.85x** | 0.281 ms/field | **10.8x** |
| 1.3x | 0.229 ms/field | 13.2x | 0.179 ms/field | 16.9x |
| 1.5x | 0.086 ms/field | 35.1x | 0.075 ms/field | 40.6x |

At the optimistic 10x (0.3 ms/field) the model predicted T=2 3.20 s / 1.22x
and T=4 3.47 s / 1.13x. The measured bitmap is 11.640 s / 0.335x, so the
required 5.85x/10.8x reduction was **not** achieved; even the best plain-field
case (9.825 s, 0.397x) is far from the threshold. The per-field threshold is
therefore informative only as a design bound: the actual bottleneck is the
barrier plus cross-slice cache-line traffic, which the bitmap does not remove.

#### 0.6.7 Final scheme table

| scheme | measured result | verdict |
|---|---|---|
| A level-synchronous + wave merge | 90+ levels, >200 barriers/cycle | eliminated by construction |
| B slice + fixed-point (contiguous, block-cyclic, skew) | best T=2 **5.024 s / 0.777x** (skew, 26 fields); K=64 10.871 s / 0.359x; bitmap 11.640 s / 0.335x; plain-field 9.825 s / 0.397x | **negative; no speedup** |
| C independent components | 794+1, one real component | no parallelism |
| D fine-grained wavefront (gates) | one-pass bound 1.27x T=4 | not competitive; not built |

#### 0.6.8 Conclusion

**Synchronization and cross-core communication cost more than the parallel
gain.** The best T=2 point is 0.777x, the bitmap is 0.335x, and the best
plain-field case is 0.397x; T=4 is statically above G2 and was not built. The
available parallelism granularity of this EIR (795 groups, 136 active
groups/cycle, 175 cross-slice edges/phase at K=64) is too fine for a
barrier-per-pass, cache-coherent shared-memory MT execution. **Keep T=1; stop
the MT design.**

If the program is continued, the only credible direction is a different
execution model: coarser mtasks (many groups per task with internal data
locality), hot-group replication to remove cross-slice edges, or a
producer/consumer dataflow without a per-pass barrier. That requires redoing
the grouping and the codegen; it is out of scope for this EIR and is not
recommended on the current partition.

## 1. What was measured and how (g320 study, historical)

Sections 1-13 describe the g320 measurements made before the Stage 4b
baseline switch. The current g192 numbers are in section 0. The g192 raw files
are `bench/results/mt/*_g192*`; the g320 files keep their original names.

| # | artifact | script / command | raw data |
|---|---|---|---|
| 1 | settle passes, per-phase groups/ops, activation edges | `bench/mt/trace_active.py` | `out/mt/trace_full_count.bin`, `out/mt/trace_prefix_200k.bin`, `bench/results/mt/trace_summary_{full,prefix}.json` |
| 2 | group DAG, levels, waves, fanout, fields | `bench/mt/dag.py` | `bench/results/mt/dag.json` |
| 3 | per-group fields, cross-slice fields | `bench/mt/dag.py`, `bench/mt/partition_fields.py` | `bench/results/mt/dag.json`, `partition_fields.json` |
| 4 | barrier ns, T=1..8, 0/250 ops | `bench/mt/barrier_bench.cpp` | `bench/results/mt/barrier_summary.csv` |
| 5 | Verilator MT T=1/2/4/8 | `bench/mt/verilator_mt.sh` | `bench/results/mt/verilator/` |
| 6 | partition replay | `bench/mt/sim_partition.py` | `bench/results/mt/partition_sim.json` |
| 7 | T=1 byte identity | `cmp` against the frozen source | `bench/results/mt/` |

Instrumentation is a measurement-only generator mode, `--profile-mt
none|full|count` (default `none`). With `none` the emitted `model.cpp` and
`model.h` are byte-identical to the frozen model (verified with `cmp`). `full`
records, per settle call, the phase, entry seed mask, the evaluated-group mask,
the unique cross-group activation targets `(src,dst)`, and the op count;
`count` records the counters and the whole-run eval/pair histograms only.
`GSIM_MT_TRACE=<path>` turns it on at run time; `GSIM_MT_MODE=count` selects
count mode.

The profile run is bit-identical on the golden image (UART 513 B sha
`0a299bbf...`, 1,510,403 cycles, good trap) and costs 9.8 s user vs 6.07 s for
the plain model, because every active group and every activation is recorded.
The full-image count trace is 70.7 MB; the 200 k-cycle full-edge trace is
217 MB.

## 2. Settle structure (task 1)

Per settle call, the frozen model walks 65 activity words once, in group-id
order, and clears each visited word. Group ids are topological, so a producer
is always evaluated before its consumers; an activation to the same word sets
a bit at a higher position, which the same walk still visits. This makes one
pass exact. Instrumentation confirms it at run time: every activation target
is in the evaluated mask of its own settle call (`second_pass_records = 0`),
every `dst > src`, and `leftover_words = 0` everywhere.

| phase | settle calls (full image) | groups evaluated / call | ops / call | ops share | leftover |
|---|---:|---:|---:|---:|---:|
| pre-edge | 1,514,230 | 0.003 (max 518, first cycle) | 0.82 | 0.003% | 0 |
| post-edge | 1,514,230 | 103.4 (p50 67, p90 237, max 409) | 25,017.7 (p50 17.1 k, p90 45.5 k) | 99.997% | 0 |

Full-image totals: 37,883,796,357 primitive ops over 1,514,230 step calls
(25,018.5 ops/cycle; the Step 2 `A` of 25,082 differs only by cycle count).
156,565,491 group evaluations post-edge (4,464 pre-edge); the evaluated-group
count equals the active-group count because the frozen model never re-enters a
group. 326,413,814 cross-group activation records (567 of them in the first
pre-edge settle); 2,644 of the 518x518 group pairs ever fire. Per group: every group is evaluated at least once, max
1,510,406, mean 302,259 evaluations.

Pass distribution: **1 pass for 100% of pre and post settle calls**, on both
the 200 k prefix and the full image. There is no 2-pass or 3-pass case in the
frozen model, and no reverse activation.

Pre-edge activations come only from the RAM-init input setters (3,807 cycles)
and a handful of other input changes; the other 1.51 M pre-edge calls still
scan the 65 activity words, which is the 1.78% serial cost measured in Stage 3.
In MT it is one barrier per cycle unless M2 elides it when no input changed.

## 3. Group DAG (task 2)

Independent recomputation from the EIR and group files (only the op weights are
taken from the same generator accounting; every edge, level and field count is
recomputed here). Script: `python3 bench/mt/dag.py ...`.

| metric | value | lead §1.1 |
|---|---:|---:|
| groups | 518 | 518 |
| unique cross-group value edges | 3,105 | 3,105 |
| value leaf edges | 36,144 | 23,092 (E3 cut) |
| topological levels (longest path) | **90** | 90 |
| max groups in a level | **24** (level 47) | 24 |
| max static ops in a level | 6,680 (level 47) | 6.7 k |
| weakly connected components | **1** | 1 |
| max fanout (distinct consumer groups) | **159** (group 135) | 159 |
| max fanin | **26** (group 45; also 103) | 26 |
| longest static chain | 90 groups, 23,565 ops | — |

The lead's pre-analysis is confirmed exactly. Levels 19-28 are single-group
chains; the wide levels are 43-50 (14-24 groups, 3.7-6.7 k static ops). The
largest group by op weight is 320 ops (group 101); the mean is 244.3. All
3,105 value edges cross at least one level (568 jump exactly one level; the
maximum jump is 89 levels), which is why level/wave scheduling has no slack. Since
the poset height is 90, Dilworth gives a lower bound of **90 antichain waves**
to cover the DAG; a wave-limited list schedule needs:

| wave budget (ops) | waves | max wave load |
|---|---:|---:|
| none | 90 | 6,680 |
| 640 (T=2, 320 ops/thread) | 216 | 640 |
| 1,280 (T=4) | 115 | 1,280 |
| 2,560 (T=8) | 92 | 2,542 |
| 4,000 | 90 | 3,980 |

Option A therefore needs 115 barriers per settle phase at T=4, i.e. ~230 per
cycle. At the measured 220 ns/barrier that is 76 s of barrier time over 1.51 M
cycles before any work. **A is discarded.**

The static chain (23,565 ops) is not the binding critical path: on the actual
trace the *dynamic* critical path of the active subgraph is 2,292 ops/phase
mean (p50 1,753; p90 4,010; max 11,619), because the groups on the long static
chain are rarely active together. The dynamic critical path does not bind at
T=4 (the per-slice active work is larger), but it caps very wide thread counts.

## 4. Fields, edges and hazards (task 3)

| metric | value |
|---|---:|
| cross-group (field, consumer-group) pairs | 12,346 |
| fields with at least one cross-group reader | 4,321 |
| cross-group field reads (leaf references) | 23,092 |
| backward field pairs (reader group < writer group) | **0** |
| reg state edges (reg-owner group -> reader group) | 1,314 |
| input activation edges (input var -> reader group) | 147 |

WAR: a field has exactly one writer group, and every value edge goes forward in
group id, so there is no write-after-read *ordering* hazard on a field. The
real hazard is concurrent read/write of a cross-slice field in the same pass.
The count of those fields for the selected partition is in section 6.

Supernodes (static fanout > 100): group 135 (fanout 159, 120 ops, 35 output
fields, 1,355 cross consumers) and group 137 (fanout 128, 256 ops, 32 output
fields, 917 cross consumers). Active fanout from the full-image pair
histogram: groups 137, 135, 136, 139, 8, 138, 3, 21, 7, 140 (top 10, 6.9-29.2 M
activations each). These six consecutive groups are the hot front of the
datapath and dominate cross-slice traffic.

Static-ops-balanced contiguous partitions (8-group-word aligned):

| T | ranges | static ops per slice | cross group pairs | cross field reads | unique cross fields (class 0/1/wide) |
|---:|---|---|---:|---:|---:|
| 2 | 0-255, 256-517 | 62,950 / 63,586 | 1,175 | 4,063 | 1,996 (1,991/3/2) |
| 4 | 0-143, 144-263, 264-375, 376-517 | 32.6/32.5/30.5/30.8 k | 1,893 | 7,499 | 2,512 (2,507/3/2) |
| 8 | 8 x ~65 groups | 14.8-16.6 k | 2,200 | 8,543 | 3,007 (2,996/9/2) |

So a static partition puts 61% of the value group pairs across a boundary at
T=4, and 2,512 fields need cross-slice access. Of those, only 5 are wider than
64 bits (widths 71, 71, 127, 138, 1017), so a relaxed 64-bit atomic field is
the dominant case and is a plain load/store on x86. The selected
activation-balanced partition has 6 wider fields (71, 71, 71, 127, 138,
1017).

## 5. Barrier cost (task 4)

`bench/mt/barrier_bench.cpp`, cores `3,4,5` (three dedicated cores; T=4/8 are
oversubscribed and marked). Three runs, median ns/barrier:

| T | spin (padded) | spin + fetch_or OR | spin + yield | dissemination | condvar |
|---:|---:|---:|---:|---:|---:|
| 1 | 6.6 | 15.3 | 6.6 | 1.1 | 5.9 |
| 2 | 293 | 367 | **98** | **98** | 12,369 |
| 3 | 549 | 635 | **165** | 238 | 14,928 |
| 4* | 4.0e6 | 4.0e6 | 11.7e3 | — | 15.9e3 |
| 8* | 8.0e6 | 8.0e6 | 24.0e3 | — | 19.3e3 |

The dissemination T=3 point is from `bench/results/mt/barrier/dissemination_run.csv`;
the other columns are the medians of the three `run*.csv` files.
`*` oversubscribed: 4 or 8 spinning threads on 3 cores. A pure spin barrier
then waits for a scheduler time slice (~4 ms/barrier at T=4) and is unusable.
The table is the strongest resource constraint of the design: **M2 must never
run more spinning threads than dedicated cores.** With `sched_yield` backoff
the oversubscribed case falls to 12-24 us/barrier, still far above budget.

Candidate for M2: padded sense-reversing spin with a `pause` loop and
`sched_yield` every 1024 spins, plus per-thread OR slots (no `fetch_or` on the
hot line). Measured cost at dedicated-core T=3 is 165 ns; T=4 is extrapolated
at 200-250 ns because the fourth dedicated core was not available in M1. The
condition-variable barrier is 10-16 us at T>=2 and is rejected for the hot
loop.

Budget with 220 ns/barrier: one pre barrier plus 2-3 post passes per cycle is
3.3 barriers/cycle = 0.73 us/cycle = **1.11 s over the full image**, 18% of the
serial wall, before any work. At 100 ns it would be 0.5 s. Per-cycle budget:

| barriers/cycle | T=2, 100 ns | T=4, 220 ns | T=8, 420 ns |
|---:|---:|---:|---:|
| 1 | 0.10 us (2.5%) | 0.22 us (5.4%) | 0.42 us (10.3%) |
| 2 | 0.20 us (4.9%) | 0.44 us (10.8%) | 0.84 us (20.7%) |
| 3 | 0.30 us (7.4%) | 0.66 us (16.2%) | 1.26 us (31.0%) |

(percent of the 4.04 us serial cycle).

## 6. Partition replay (task 6)

`bench/mt/sim_partition.py` replays the recorded 200 k-cycle activation graph.
Per pass, each slice evaluates its active groups in id order; same-slice
activations are absorbed; cross-slice activations are either absorbed when the
producer finishes before the consumer slice reaches the target ("optimistic",
the MT-PROGRAM §4.6 model) or deferred to the next pass ("defer", a
drain-at-pass-start inbox). "pull" waits for active predecessors and evaluates
each group once; "gates" is a one-pass fine-grained wavefront bound (see 6.2).
Wall model: `n_cycles * (452 ns serial pre+commit) + 0.1441 ns * sum over
passes of the slowest slice's active ops + barriers * barrier ns`. The serial
constants are calibrated so the T=1 model reproduces the 6.111 s baseline
(0.684 s serial + 5.43 s op work).

### 6.1 Contiguous slices, T=4

20,000 sampled program cycles (of 200 k), barrier 220 ns. `work` is the mean
sum over passes of the slowest slice's active ops per cycle; `ideal` is the
same at one pass; `imb` is max/mean of per-slice active ops per cycle. The
crossing count is per settle phase; the pre phase adds one pass with ~0 work
and ~0 crossings, so the per-cycle crossing count is the post value and the
per-cycle barrier count is 1 + post passes.

| partition | policy | 1/2/3/4 passes | cross edges/phase | work | ideal | imb | wall | speedup |
|---|---|---|---:|---:|---:|---:|---:|---:|
| static ops | optimistic | 1321/13892/751/4036 | 129 | 17,243 | 10,993 | 2.23 | 5.57 s | 1.10x |
| static ops | defer | 6/15185/108/4701 | 129 | 20,444 | 10,993 | 2.00 | 6.30 s | 0.97x |
| group count | optimistic | 1316/13861/551/4272 | 86 | 17,732 | — | 2.24 | 5.68 s | 1.08x |
| **active balanced** | **optimistic** | **2686/8097/9217** | **102** | **15,033** | **10,538** | **1.71** | **5.07 s** | **1.20x** |
| active balanced | defer | 6/10014/9980 | 102 | 17,260 | 10,538 | 1.74 | 5.62 s | 1.09x |
| active balanced | pull | 6/657/16942/2395 | 102 | 18,361 | 10,538 | 1.72 | 6.05 s | 1.01x |

T=2 (best active balanced): 1/2 passes 1321/18679, work 19,667, wall 5.42 s,
**1.13x**. T=8 (best active balanced): 1146/6683/9078/3025/68, work 10,503,
wall 5.34 s, **1.15x** with a 420 ns barrier extrapolation; at 500 ns it falls
to 1.06x, so T=8 is barrier-dominated and needs the dedicated-core
measurement.

Pre-phase elision: the timed loop sets no inputs, so the pre settle is a no-op
after RAM init (3,807 cycles). Removing one barrier and the 72 ns scan per
cycle gives B 4.63 s (**1.32x**) and gates 4.37 s (**1.40x**); at T=8 gates is
3.50 s (1.75x). This is a required M2 optimisation, not part of the 1.20x
table above.

Barrier sensitivity at T=4 (active balanced, optimistic; everything else
fixed): 0 ns -> 3.96 s (1.54x), 100 ns -> 4.47 s (1.37x), 220 ns -> 5.07 s
(1.20x), 250 ns -> 5.22 s (1.17x). The stop-rule verdict holds for the measured
98-165 ns T=2/T=3 barrier and for any plausible dedicated-core T=4 value; only
a barrier below ~145 ns would cross 1.3x.

The selected partition is the activation-balanced one: it minimises the
sum of full-image cross-slice activation weights subject to every slice's
average active ops within 5% of the mean. Its ranges at T=4 are
`[0,88) [88,200) [200,400) [400,518)`; static ops are deliberately unbalanced
(18.4/29.0/55.3/23.8 k) because average active ops are balanced
(6.16/6.47/6.31/6.08 k). Cross-slice fields: 1,925 unique (class 0: 1,919,
class 1: 4, wide: 2), 5,673 field/reader-group pairs. The cross-slice matrix is
`0->1 403, 0->3 1806, 1->2 2666, 1->3 528, 2->3 270`: most traffic jumps over
one or two slices, which is why even the balanced partition needs 2-3 passes.

### 6.2 Why the passes cost so much, and the one-pass bound

The unit of re-evaluation is a whole group (~250 ops). In the optimistic model
almost every phase has at least one late cross-slice edge, so 93% of phases run
2-3 passes and the deferred groups are evaluated twice. The ideal one-pass
work at T=4 is 10,538 ops/cycle; the actual schedule spends 15,033. The actual
work alone, with a free barrier, is 1.54x; the barrier brings it to 1.20x. The
ideal single-pass, zero-barrier ceiling is 2.06x.

A fine-grained wavefront ("gates": each group waits for its cross-slice
producers with per-slice progress words instead of a barrier per pass) keeps
one pass. Its optimistic bound is the per-phase completion time of the dynamic
gate DAG, not the sum of per-pass maxima. Measured at T=4 (active balanced,
20 k cycles): one pass always, completion 15,850 ops/cycle, wall 4.81 s,
**1.27x**; at T=8: 10,481 ops, 4.24 s, 1.44x. The gate waits are on static
cross-slice predecessors, so a consumer waits for the producer slice to pass
the pred even when the pred is inactive; that is why the one-pass bound is no
better than the barrier model. The bound also ignores producer stalls and all
cache-line traffic, so it is an upper bound, not a forecast.

### 6.3 Block-cyclic, stratified and hot owner maps

The contiguous partition still leaves a slice idle in 76% of phases at T=4 and
has a per-cycle max/mean of 1.71. The following owner maps break id
contiguity while keeping each slice's internal execution order ascending:

- `blockcyclic_K`: K contiguous runs by group id, run `r` owned by slice
  `r % T` (K=4/8/16/32/64).
- `stratified_word`: activity word `w` owned by slice `w % T` (K = 1 word).
- `hot_cons`: groups 135-140 plus their 197 direct consumers (198 groups,
  43% of static ops) in slice 0; the rest block-cyclic.
- `hot6`: only groups 135-140 in slice 0; the rest block-cyclic.

20k sampled cycles, same wall model (0.1441 ns/op; 220 ns barrier at T=4,
100 ns at T=2, 420 ns at T=8). The last two columns remove the one empty pre
barrier and its 72 ns scan per cycle, the same accounting as the contiguous
1.32x number.

| T | partition | passes 1/2/3/4/5/6+ | cross/phase | work ops | imb | idle | bar/cyc | wall s | speedup | pre-elided wall | pre-elided speedup |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| T=2 | `blockcyclic_t2_k4` | 2481/16369/1150/0/0/0 | 76 | 15330 | 1.22 | 0.00 | 2.93 | 4.47 | 1.37 | 4.21 | 1.45 |
| T=2 | `blockcyclic_t2_k32` | 9869/3781/2453/3649/223/248 | 96 | 17864 | 1.07 | 0.00 | 3.03 | 5.04 | 1.21 | 4.78 | 1.28 |
| T=2 | `stratified_word_t2` | 2256/7315/5244/2094/2525/3091 | 105 | 20944 | 1.09 | 0.00 | 3.86 | 5.84 | 1.05 | 5.58 | 1.10 |
| T=2 | `active_bal_t2` | 1321/18679/0/0/0/0 | 78 | 19667 | 1.24 | 0.00 | 2.93 | 5.42 | 1.13 | 5.16 | 1.18 |
| T=4 | `blockcyclic_t4_k4` | 1317/14291/4392/0/0/0 | 78 | 15859 | 2.24 | 0.76 | 3.15 | 5.20 | 1.18 | 4.75 | 1.29 |
| T=4 | `blockcyclic_t4_k8` | 1155/10106/7116/1543/80/80 | 118 | 12818 | 1.58 | 0.00 | 3.46 | 4.64 | 1.32 | 4.19 | 1.46 |
| T=4 | `blockcyclic_t4_k16` | 2188/7197/8196/2086/333/333 | 133 | 13179 | 1.64 | 0.00 | 3.56 | 4.75 | 1.29 | 4.30 | 1.42 |
| T=4 | `blockcyclic_t4_k32` | 1750/11146/4306/1965/678/833 | 142 | 10100 | 1.42 | 0.00 | 3.46 | 4.04 | 1.51 | 3.60 | 1.70 |
| T=4 | `blockcyclic_t4_k64` | 2457/8713/4922/3009/734/899 | 144 | 10636 | 1.27 | 0.00 | 3.57 | 4.19 | 1.46 | 3.75 | 1.63 |
| T=4 | `stratified_word_t4` | 1781/5320/7608/3331/1717/1960 | 151 | 11787 | 1.25 | 0.00 | 3.93 | 4.57 | 1.34 | 4.12 | 1.48 |
| T=4 | `active_bal_t4` | 2686/8097/9217/0/0/0 | 101 | 15033 | 1.71 | 0.76 | 3.33 | 5.07 | 1.20 | 4.63 | 1.32 |
| T=4 | `hot_cons_t4_k8` | 3588/9636/1845/2859/1133/2072 | 90 | 15268 | 1.72 | 0.53 | 3.56 | 5.20 | 1.18 | 4.76 | 1.28 |
| T=4 | `hot6_t4_k16` | 2486/6401/8718/2068/327/327 | 132 | 13243 | 1.65 | 0.00 | 3.57 | 4.76 | 1.28 | 4.32 | 1.41 |
| T=8 | `blockcyclic_t8_k16` | 1430/7003/7925/3166/476/476 | 153 | 8551 | 2.01 | 0.26 | 3.71 | 4.91 | 1.24 | 4.17 | 1.47 |
| T=8 | `blockcyclic_t8_k32` | 810/9492/5448/2852/918/1398 | 159 | 7888 | 2.01 | 0.26 | 3.75 | 4.79 | 1.28 | 4.05 | 1.51 |
| T=8 | `stratified_word_t8` | 810/6324/7358/2921/1294/2587 | 174 | 7762 | 1.65 | 0.00 | 4.13 | 5.01 | 1.22 | 4.26 | 1.43 |
| T=8 | `active_bal_t8` | 1146/6683/9078/3025/68/68 | 157 | 10503 | 2.30 | 0.76 | 3.71 | 5.34 | 1.15 | 4.59 | 1.33 |

What changed:

- Block-cyclic works as hypothesised: K=32 lowers the per-cycle max/mean from
  1.71 to 1.42 and idle-slice phases from 0.76 to 0.00; stratified (word
  round-robin) goes to 1.25/0.00. The active work is packed into all slices.
- The price is more cross-slice edges (102 -> 142 for K=32, 151 for
  stratified) and more passes (K=32: 8.8% 1-pass, 55.7% 2-pass, 21.5% 3-pass,
  9.8% 4-pass, 4.2% 5-6-pass; stratified reaches 9 passes). It is not
  explosive, and the better work packing wins: work 15,033 -> 10,100 at K=32,
  wall 5.07 -> 4.04 s, speedup 1.20 -> **1.51x** raw / **1.70x** with the
  empty pre settle elided.
- K is not monotonic: T=4 K=4 1.18x, K=8 1.32x, K=16 1.29x, K=32 1.51x,
  K=64 1.46x. K=32 is the best; K=64 adds passes and cross traffic without
  more balance. T=2 picks K=4 (1.37x raw / 1.45x pre-elided); T=8 picks K=32
  (1.28x / 1.51x).
- Stratified has the best balance but the most passes and the highest cross
  traffic (151/phase), so it is not the fastest.
- `hot_cons` is the worst: the hot cone is 198 groups / 43% of static ops and
  makes one overloaded slice (0.93x at T=2, 1.14x at T=4, 47-53% idle).
  `hot6` (the six hot groups only) is 1.28x at T=4, still below K=32. The
  "put 135-140 and their consumers together" rule does not work at this
  granularity.
- Cross-slice fields: K=32 T=4 has 3,169 fields (3,146 <=64-bit, 21 class-1,
  2 wide: 138 and 1017 bits), versus 1,925 for the contiguous active-balanced
  partition. The unmodelled cache-line cost is therefore larger for K=32, so
  its 1.51/1.70 is more optimistic than the contiguous number. This is the
  main reason to prototype one real cross-slice edge before M2 commits.

Cross-slice field totals for the final candidates:

| T | partition | fields | <=64-bit | class-1 (16 B) | wide (>128-bit) | field reads |
|---:|---|---:|---:|---:|---:|---:|
| 2 | blockcyclic K=4 | 2,352 | 2,344 | 5 | 3 (138/236/1017) | 4,445 |
| 4 | blockcyclic K=32 | 3,169 | 3,146 | 21 | 2 (138/1017) | 8,022 |
| 8 | blockcyclic K=32 | 3,348 | 3,325 | 21 | 2 (138/1017) | 8,955 |
| 4 | contiguous active_bal | 1,925 | 1,919 | 4 | 2 (138/1017) | 5,673 |

**Judgment.** Under the same accounting as the earlier 1.32x contiguous
conclusion (empty pre settle elided), block-cyclic K=32 at T=4 is 1.70x, above
the 1.6x threshold, so **M2 should use block-cyclic K=32 for T=4** (K=4 for
T=2, K=32 for T=8). Under the raw accounting with the pre barrier it is 1.51x,
still well above every contiguous option (best contiguous 1.32x pre-elided /
1.20x raw) and above the 1.4x "both stuck" threshold.

The 1.6x threshold needs a dedicated T=4 barrier of at most **262 ns**: K=32
has 5.24 M barriers, so 300 ns gives 1.52x and 400 ns gives 1.35x. The measured
T=2/T=3 spin+yield barriers are 98/165 ns, so 262 ns is plausible but not yet
measured on four dedicated cores; do that before M2 commits.

## 7. Verilator MT baseline (task 5)

Same image, `bench/mt/verilator_mt.sh`, isolated `NPC_OBJ_DIR`/`BIN_NPC`
overrides so the existing single-thread binary is untouched (verified by
sha256 before/after; see `bench/results/mt/verilator/tN.build.meta`).
`CONFIG_SIM_THREADS=N` is a make override; it is **not** part of the config
hash, so without the path overrides the MT build would overwrite the
single-thread build directory.

| build | binary | wall median (min/med/max) | speedup vs T=1 | UART | cores / threads |
|---|---|---:|---:|---|---|
| T=1 | `.../ysyx_26030103_npc` | 12.60 s (12.54/12.60/12.70) | 1.00x | golden | 3,4,5 / 1 |
| T=2 | `out/mt/verilator/t2/npc_t2` | 9.68 s (9.67/9.68/9.74) | 1.30x | golden | 3,4 / 2 |
| T=4 | `out/mt/verilator/t4/npc_t4` | 7.01 s (6.98/7.01/7.01) | 1.80x | golden | 3,4,5,8 / 4 |
| T=8 | `out/mt/verilator/t8/npc_t8` | 6.97 s (6.91/6.97/7.07) | 1.81x | golden | 3,4,5,8,9,10,11,12 / 8 |

Every run: `HIT GOOD TRAP`, PC `0x80003aa6`, 1,510,403 cycles, 513-byte UART
sha `0a299bbf...`, exit 0. `user/wall` is 1.99 (T=2), 3.97 (T=4) and 7.92
(T=8). The T=8 round 1/3 waited for an unrelated `npc` on core 11 to finish
before the timed run (the wrapper checks every target core and holds
`bench.lock`); the reported rounds are clean.

**Build bug fixed in this revision.** The first T=4/T=8 build ran `make` under
`taskset -c 3,4,5`; the Makefile sets `NPROC_MAX := $(shell nproc)`, so
`NPROC_MAX` became 3 and `SIM_THREADS` was clamped to 3. Both logs said
`--threads 3` and the two binaries were byte-identical; the "at most 4 mtasks"
claim in the earlier revision was wrong. The wrapper now passes
`NPROC_MAX=24` (plus `NPROC=2` for `-j2`) and rejects a build whose log does
not say `--threads $N`. Corrected builds:

| T | verilator log | sha256 | mtask max index / unique tokens | text bytes |
|---:|---|---|---:|---:|
| 4 | `--threads 4` | `139869b7...` | 44 / 45 | 2,180,608 |
| 8 | `--threads 8` | `de59e5e7...` | 92 / 93 | 2,196,424 |

The two shas differ and the generated code contains 45/93 mtask functions, so
Verilator does not cap this design at four mtasks. Wall still saturates at
~4 threads: T=8 uses 2x the CPU of T=4 (55.1 s vs 27.8 s user) for no wall
gain, so the useful parallel width of this design is about four workers.

**G3 impact.** The corrected Verilator T=4 is 7.01 s (the old wrong build was
7.40 s). GSIM B is 5.07 s raw / 4.63 s with the empty pre settle elided, and
the block-cyclic K=32 candidate is 4.04 s raw / 3.60 s pre-elided, so G3
(GSIM T=4 <= Verilator T=4) is still met with a 1.7-1.9x margin. T=1 remains
the same-day 12.60 s reference on the same cores.

## 8. Scheme comparison and selection

### 8.1 Current selection (g192 + P7): no MT scheme selected

| scheme | measured result | verdict |
|---|---|---|
| A level-synchronous + wave merge | 90+ levels, >200 barriers/cycle | eliminated by construction |
| B slice + fixed-point (contiguous, block-cyclic, skew) | best T=2 **5.024 s / 0.777x** (skew, 26 fields); K=64 10.871 s / 0.359x; bitmap 11.640 s / 0.335x; plain-field 9.825 s / 0.397x | **negative; no speedup** |
| C independent components | 794+1, one real component | no parallelism |
| D fine-grained wavefront (gates) | one-pass bound 1.27x T=4 | not competitive; not built |

**Selection: none. Keep T=1.** The revised 1.15x gate (3.393 s) is not reached
by any measured T=2 point; the best is 5.024 s (0.777x). T=4 is statically
above G2 (work+barrier 2.305 s > 2.17 s) and was not built. The bottleneck is
synchronization plus cross-slice field cache-line traffic; removing the RMW
(bitmap 0.335x, plain-field 0.397x) does not recover the wall. The owner maps
remain published for reference; they are not a recommended deployment. The
only credible continuation is a different execution model (coarser mtasks,
hot-group replication, or dataflow without a per-pass barrier), which requires
redoing grouping and codegen.

### 8.2 Historical g320 comparison

| scheme | measured basis | verdict |
|---|---|---|
| **A level-synchronous + wave merge** | 90 levels; 115 waves at 320 ops/thread; 115 barriers/phase | dead: ~230 barriers/cycle, >76 s of barrier time |
| **B contiguous slices + fixed-point** | replay: 1.20x raw / 1.32x pre-elided at T=4 (5.07/4.63 s) | works, but leaves 76% idle-slice phases |
| **B' block-cyclic B (selected)** | replay: **1.51x raw / 1.70x pre-elided** at T=4 (4.04/3.60 s), 1.37x/1.45x T=2, 1.28x/1.51x T=8 | best measured; M2 partition |
| **C independent components** | 1 weakly connected component | no parallelism (<=1.0x) |
| D fine-grained wavefront (gates) | one-pass bound: 1.27x T=4, 1.44x T=8 | not better than B'; see section 10 |

**Historical selection (g320): B with the block-cyclic K=32 partition at T=4**, not the
contiguous one. The measured expectation is 1.51x raw or 1.70x with the empty
pre settle elided, versus 1.20x/1.32x for contiguous. G3 is met; G2 (1.8x,
3.40 s) is missed by ~0.2 s in the optimistic pre-elided model and more once
the cross-slice cache traffic is charged, and the 1.6x point needs the
dedicated T=4 barrier to stay at or below 262 ns (300 ns gives 1.52x). Section
9 specifies the algorithm; section 9.7 adds the block-cyclic owner map. Section 10 lists what D would
need.

### 8.3 Top risks and mitigations


The g192/Clang+P7 real-layout measurement in section 0.5 supersedes the
estimates below: the full-layout extra is **1.787 us/phase** (0.948 edge +
0.839 drain), so 174.8 edges/phase costs 2.71 s and T=4 becomes 5.01 s full /
4.00 s optimized drain / 3.74 s edge-only. The 0.4-1.0 us thresholds are both
crossed; the K=64 design fails G2, and the revised 1.15x gate also fails
(measured T=2 best 0.777x). The final negative result is in section 0.6.

1. **Cross-core cache-line traffic is not in the wall model.** Each cross-slice
   activation writes a field and a pending bit; the consumer reads them. The
   replay counts ~142 cross-slice activations per phase for block-cyclic K=32
   at T=4, but charges no cache-line transfer. A transfer is 40-100 ns on this host; if even 30 per
   cycle are cold, that is +1.2-3.0 us/cycle, which would erase the remaining
   gain. Mitigation: before M2 commits, build a two-slice spike that measures
   one real cross-slice group edge end to end; pad pending words and fields by
   owner; abandon if the measured cost exceeds 0.2 us/cycle. (Keeping the hot
   supernodes plus their consumers in one slice was measured and is worse:
   `hot_cons` is 1.14x at T=4.)
2. **Spin barrier vs core count.** The measured barrier is 98 ns at T=2 and
   165 ns at T=3, but 4/8 spinning threads on 3 cores collapse to 4-8 ms per
   barrier. Mitigation: enforce threads <= dedicated cores, pin, use the
   yield-backoff spin barrier, and never benchmark T=4 on 3 cores. If only 3
   cores are available for the final A/B, T=2 is the only usable point.
3. **T=1 regression / correctness.** The MT code must not change the T=1
   source, and the cross-slice fields, inbox words and dirty lists are new
   concurrency state. Mitigation: byte-identity check plus 3-round T=1 A/B;
   serial commit; relax/acquire on pending words; TSan on the 200 k prefix
   before any timing run; golden checks at every T.

A fourth risk, load imbalance, is measured rather than mitigated: the best
contiguous partition still has max/mean per-slice active ops 1.71 at T=4, and
2-3 passes are the norm. A non-contiguous, level-interleaved partition could
balance better but breaks the forward-edge and word-ownership invariants.

## 9. Option B: exact algorithm for M2

### 9.1 Partition and code layout

- Slices are contiguous group ranges aligned to 8-group activity words. At
  T=4 use `[0,88) [88,200) [200,400) [400,518)` (activation-balanced);
  regenerate for other T with `sim_partition.py`'s `word_boundaries`.
- `settle_slice_q()` contains the group bodies of slice `q` only. `settle_cN`
  chunking is kept inside each slice so code size and layout stay close to the
  T=1 model. `stats.json` records ranges, per-slice active ops, cross fields.
- T=1 must still emit the existing `settle_cN()`/`settle()` chain and no MT
  code (section 11).

### 9.2 Activity representation

- Each slice owns a private `uint8_t active_[n_words_q]` (plain, no atomics):
  only its thread writes it. A group activated from inside the slice sets the
  bit directly; the slice walks its own words in id order.
- Cross-slice activation: a per-(producer slice, consumer slice) pending word,
  padded to a cache line. The producer ORs the target bit into its own pending
  word with a plain store (it is the only writer); the consumer drains it at
  pass start with an acquire load, or polls it at word granularity if the
  same-pass optimisation is used. There is no `fetch_or` RMW on a shared line.
- Activation is a bit set, not a counter; multiple changed fields for the same
  consumer collapse. This matches the frozen model's idempotent field writes.

### 9.3 Pass loop and termination

```
for each settle phase:
  pass = 0
  do:
    pass += 1
    drain cross pending words into active_ (acquire)
    for each group in slice in id order:
      if active bit: evaluate group; on each changed field, activate consumers
                    (same slice: set bit; other slice: OR pending target)
    total_cross = spin_barrier_or(cross_count_this_pass)   // release/acquire
    cross_count_this_pass = 0
  while total_cross != 0
```

- The first pass is seeded from input setters (pre) or commit (post). Skip the
  pre phase entirely when no input setter ran since the previous step (a
  single `inputs_dirty_` flag): the harness sets inputs only during RAM
  init/reset, so 1.51 M program cycles avoid one barrier and the 65-word scan.
- Termination is the OR of all slices' cross counts; zero means every
  activation was intra-slice and the phase is a fixed point.
- Passes are 2-3 per cycle in the replay. Worst case is bounded by the number
  of slices (edges only point forward in slice id).
- Optional same-pass absorption (the optimistic replay): poll the producer
  pending word before each activity word; this requires an acquire load per
  word and a per-slice progress rule. It is an optimisation; without it the
  replay's "defer" rows (1.09x) apply. M2 should start with defer (simpler,
  race-free) and only add polling if the measured pass count dominates.

### 9.4 Commit and dirty registers

- Commit stays serial between the two settle phases; input setters stay
  serial. Both may use plain activity writes because no worker runs then.
- Dirty-reg `dr%c_`/`nd%c_`/`dp%c_` become per-slice: each slice appends each
  register at most once per cycle to its own list; commit walks the T lists and
  de-duplicates, or keeps the global `dp` and appends under a serial merge.
- Memory writes, display/fwrite buffers and the finish flag stay in the commit
  thread; group bodies only write their per-sink buffers.

### 9.5 Cross-slice fields and memory order

- Each field whose writer and any reader are in different slices is emitted as
  `std::atomic<T>` with `memory_order_relaxed` load/store. On x86-64 a relaxed
  atomic of an aligned 64-bit value is a plain `mov`; a class-1 value is 16
  bytes (71/127-bit fields use a 16-byte atomic, not a plain mov) and the
  138/1017-bit fields are not lock-free. Keep the six wide fields in the same
  slice as all their readers (partition constraint) or protect them with a
  small seqlock. The selected partition at T=4 has 1,919 class-0 fields and 6
  wider ones (71, 71, 71, 127, 138, 1017 bits).
- No atomic is needed for a field read and written by the same slice.
- The barrier is the phase-level happens-before: writers release before
  arrival, readers acquire after the barrier. Cross-slice activations that are
  absorbed in the same pass need the pending-word release/acquire pair, which
  also orders the field write before the consumer's read (the consumer must
  poll the pending word before reading).
- The dirty lists and the inbox words must not share a cache line.
- Measured on the real g192 layout with clang+P7: 174.8 edges/phase costs
  **1.787 us/phase** total (0.948 edge + 0.839 drain), i.e. +2.71 s over the
  image; T=4 is 5.01 s full (0.91x), 4.00 s optimized drain (1.15x), and
  3.74 s edge-only (1.23x). The ~45 distinct field lines/phase are cheap; the
  inbox-word exchanges and the per-edge fetch_or dominate. M2 needs ~10x fewer
  cross edges, not just a batched inbox.

### 9.6 Thread pool

- `std::thread` pool created once in the constructor, one thread per slice
  (T-1 workers plus the calling thread), pinned with `pthread_setaffinity_np`
  to the benchmark's core set when `GSIM_MT_PIN` is set.
- Spin barrier: padded sense-reversing with `pause` and `sched_yield` every
  1024 spins; per-thread OR slots rather than `fetch_or`.
- Destructor joins; no condition variables in the hot loop.

### 9.7 Block-cyclic owner map (selected for T=4)

- Split the 518 group ids into K contiguous runs of 16-17 groups (K=32 at
  T=4). Run `r` is owned by slice `r % T`; slice `q` owns runs `q, q+T, ...`.
  Within a slice, groups still execute in ascending global id, so the
  generated settle body is the concatenation of the slice's runs by id.
- T=4 K=32 stats: static ops per slice 33.8/31.8/30.0/31.0 k (12% spread),
  active ops 5.5/6.7/7.1/5.7 k, per-cycle max/mean 1.42, idle phases 0, cross
  activations 142/phase, passes 1/2/3/4/5-6 =
  8.8/55.7/21.5/9.8/4.2%.
- T=2: K=4 (four runs of ~130 groups, two per slice), static 64.2/62.3 k,
  1.37x raw. T=8: K=32, static 14.3-17.4 k, 1.28x raw.
- Cross-slice fields: T=4 K=32 3,169 (3,146 <=64-bit, 21 class-1, 2 wide);
  T=2 K=4 2,352; T=8 K=32 3,348. At T=4 the 21 class-1 fields are 17x 66-bit,
  3x 71-bit and 1x 127-bit (16-byte atomics); the 138/1017-bit fields need
  same-slice placement or the seqlock fallback.
- A run boundary may split an 8-group activity word. That is fine because
  each slice owns a private active-word array; the generator emits the group
  -> (slice, local word, bit) map. Do not reuse the contiguous "word owned by
  one slice" assumption.
- Record the partition as `owner[g]` (518 bytes) and the run table in
  `stats.json`; do not recompute it at run time.

## 10. Option D (only if the lead overrides the stop rule)

Fine-grained wavefront: no barrier per pass. Each slice publishes a monotonic
progress word (the highest group id it has decided) with release; before
evaluating group `g`, the thread waits (acquire) until every cross-slice
producer's progress has passed it. Edges only point to higher slice ids, so
this cannot deadlock. One pass per phase; the phase time is the critical path
of the dynamic gate DAG. The optimistic bound in `partition_sim.json` ignores
producer stalls and all cache-line traffic; any real implementation pays
roughly one cache-line transfer per gate, which at ~100 gates/cycle is
comparable to the whole op budget. D is a research direction, not a design.

## 11. T=1 invariance (task 7)

`--threads 1` must emit the current model byte-for-byte. M2 must not change,
for the T=1 path:

- `settle_cN()` bodies, the `settle()` call chain, `commit()`, `step()`
  (still exactly `settle(); commit(); settle(); cycle_++;`), the constructor
  and the `model.h` class layout;
- `_activate_lines`, `_set_active_lines`, field arrays `fv*_`, `reg*_`,
  `reg_next_buf*_`, `active_`, dirty `dr/dp/nd`, and the input/port emission;
- group membership, group order, field indices, and `stats.json` keys the
  benchmark compares.

Concretely: gate every new emission on `threads > 1` (or on the profile flag)
and keep the MT runtime in separate emitted files (`mt_runtime.inc` and
per-slice functions) that are only included for `threads > 1`. Do not route
T=1 through the MT path, do not add `<thread>`/`<atomic>` includes or a
destructor to the T=1 header, and do not change `--threads` defaults.
Verification: `cmp` the generated `model.cpp`/`model.h` against
`b8889a79...`/`8439439d...`, then a 3-round `taskset -c 3` A/B against the
frozen source for the golden prefix and full image.

The measurement instrumentation added in M1 (`--profile-mt`) is behind a
non-default flag and already verified byte-identical in the default mode.

## 12. M2 implementation checklist

1. `gen/eir/codegen.py`: add `--threads N` (default 1) and `--partition
   FILE|auto`; use the block-cyclic owner map (K=32 at T=4, K=4 at T=2, K=32
   at T=8) recorded in `partition_sim.json` `final_candidates`; emit
   `settle_slice_q()`, the pool, the barrier, per-slice activity and dirty
   lists only when N>1.
2. `gen/eir/rt/mt_runtime.inc` (new): padded spin barrier with OR, slice
   worker loop, pending words, pinning helper.
3. `model.h` (N>1 only): slice index, barrier, inbox words, thread handles,
   destructor; keep `GsimModel` ABI.
4. Cross-slice field emission: `std::atomic<T>` relaxed for the fields in
   `stats.partition.cross_fields`; assert the six wide fields are either
   same-slice or use the documented fallback.
5. Commit: per-slice dirty lists merged serially; no change for N=1.
6. `stats.json`: `threads`, `partition.ranges`, `cross_fields`, `cross_pairs`,
   `pass_model`.
7. `bench/mt/verilator_mt.sh` and a `bench/mt/ab.py` (or M3's harness) for the
   fair T=1/2/4/8 A/B on the same image and cores.
8. Correctness first: 200 k prefix, then full image, then TSan on the prefix
   (`-fsanitize=thread`) before the timing runs.

## 13. Reproduce

All commands run from `/home/abc/gsim-sv-proto-m1`.

```sh
# frozen T=1 model and baseline (core 3)
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g320.json --cap 320 \
  --out out/stage2/final/model_plain --dirty-regs
g++ -O3 -std=c++17 -I out/stage2/final/model_plain \
  out/stage2/final/model_plain/model.cpp bench/npc_main.cpp -o out/mt/npc_t1
taskset -c 3 ./out/mt/npc_t1 <image> 200000 --uart-out out/mt/prefix.uart

# profiling model (measurement only)
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g320.json --cap 320 \
  --out out/mt/model_prof --dirty-regs --profile-mt full
g++ -O3 -std=c++17 -I out/mt/model_prof out/mt/model_prof/model.cpp \
  bench/npc_main.cpp -o out/mt/npc_prof
taskset -c 3 env GSIM_MT_TRACE=out/mt/trace_prefix_200k.bin \
  ./out/mt/npc_prof <image> 200000

python3 bench/mt/trace_active.py --trace out/mt/trace_prefix_200k.bin \
  --out bench/results/mt/trace_summary_prefix.json
python3 bench/mt/dag.py --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g320.json --out bench/results/mt/dag.json
taskset -c 9 python3 bench/mt/sim_partition.py --dag bench/results/mt/dag.json \
  --full-trace out/mt/trace_full_count.bin \
  --prefix-trace out/mt/trace_prefix_200k.bin \
  --out bench/results/mt/partition_sim.json --sample 20000 --extended

g++ -O3 -std=c++17 -pthread bench/mt/barrier_bench.cpp -o out/mt/barrier_bench
taskset -c 3,4,5 ./out/mt/barrier_bench 3,4,5 > bench/results/mt/barrier.csv

# full-image count trace (for the per-cycle means and pair histogram)
taskset -c 3 env GSIM_MT_TRACE=out/mt/trace_full_count.bin GSIM_MT_MODE=count \
  ./out/mt/npc_prof <image> 2000000

# builds use build.lock and NPROC_MAX=24; timing runs use bench.lock and the
# per-T core sets: T=2 3,4 / T=4 3,4,5,8 / T=8 3,4,5,8,9,10,11,12
bench/mt/verilator_mt.sh build 2 4 8
bench/mt/verilator_mt.sh run 1 2 4 8 3   # T=1 uses the original binary
```

All builds/benchmarks ran under `flock /home/abc/gsim-probe/build.lock`, one
benchmark at a time, builds on cores 3/4/5 with `-j2`, single-thread A/B on
core 3 with `wall/user < 1.15` (baseline 6.111-6.219 s, ratio 1.007).
