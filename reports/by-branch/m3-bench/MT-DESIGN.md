# MT design: measurements and selected scheme

Date: 2026-12-05/06. Owner: M1. Worktree `/home/abc/gsim-sv-proto-m1`, branch
`m1-design`, base `47c82eb`. Scope: measurement and design only; no parallel
model code. Inputs are the frozen Stage 2 code point
(`out/eir/npc.eir.json` sha `6da3283d...`, `npc.groups.g320.json` sha
`c152102b...`) and the frozen T=1 model regenerated from them (source sha
`b8889a79...`).

**Historical (g320, superseded by section 0).** Option A is dead by construction (90 dependency levels, 90-115
barriers per settle phase even after wave merging). Option C has no
parallelism (one weakly connected component). The contiguous slice design is
1.20x at T=4 raw / 1.32x with the empty pre settle elided, but it leaves a
slice idle in 76% of cycles. **Block-cyclic ownership fixes that**: 32 runs
round-robin over 4 slices gives **1.51x raw / 1.70x pre-elided** (4.04 s /
3.60 s), the best measured scheme. Stratified word round-robin reaches 1.34x
raw; the hot-cone grouping is the worst (1.14x). G3 is comfortably met (GSIM
3.60-4.04 s vs Verilator T=4 7.01 s); G2 (3.40 s) is close but not guaranteed
because the cross-slice cache-line cost is not in the model. M2 should use
block-cyclic K=32 at T=4, K=4 at T=2, K=32 at T=8.

The frozen T=1 model is exactly one settle pass: every recorded activation
targets a later group and no active bit is ever left over (0/203,827 pre and
post settle calls on the 200 k prefix; 0/1,514,230 on the full image). The
pre-edge settle evaluates 3.3e-5 of all ops; the post-edge settle is 99.997%.

## 0. Current baseline: maskor + g192 (2026-12-06)

This section supersedes the g320/6.111 s study in sections 1-13. The Stage 4b
default is `--activation maskor` + `--groups npc.groups.g192.json --cap 192`;
the T=1 full-NPC baseline is **5.024 s** (Stage 4b gate, core 6; same-day
core-3 measurement 5.019 s). The g192
artifact is sha `2b112c92...` (795 groups, 100 activity words). The generated
default model from this branch is byte-identical to the Stage 4b g192 model
(`cmp`, sha `3fb68096...`), and the 200 k prefix is golden.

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

### 0.2 Calibration and barrier

- `OP_NS = 0.1322 ns/op`, `PRE_NS = 111 ns/cycle`, `COMMIT_NS = 366 ns/cycle`
  (Stage 4b 5.024 s target; pre/commit scaled from the Stage 3 phase split to
  the faster host and the 100-word pre scan). Same-day core-3 T=1 run:
  **5.019 s** (5.013/5.019/5.022), user 4.955 s, `wall/user = 1.013`, golden;
  fitting `OP_NS` to 5.019 gives 0.1320, so the calibration is exact within
  0.1%.
- Barrier T=4 dedicated (cores 3,4,5,8, spin+yield, 3-run median):
  **215.2 ns** (0 ops), 615.6 ns (250 dummy ops); the model uses 215 ns.
  T=2 100 ns, T=8 420 ns (extrapolated; T=8 needs 8 dedicated cores).
- Verilator T=4 is unchanged at **7.01 s** (the corrected `--threads 4` build on
  3,4,5,8). G3 is comfortably met.

### 0.3 Block-cyclic rescan (K = number of runs)

The g192 groups are split into K contiguous runs by group id; run `r` is owned
by slice `r % T`. Each slice executes its groups in ascending global id. The
scan uses the 200 k activation trace (20 k sampled cycles) and the calibrated
costs above. `pre c1` is the empty pre settle elided with a serial commit;
`pre c4` additionally divides the commit by 4.

**T=4**

| partition | passes 1/2/3/4/5/6/7+ (20k) | cross/phase | work ops | max/mean | idle | wall raw c1 | pre c1 | pre c4 | speedup raw | speedup pre c1 | speedup pre c4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| K=8 | 865/10113/4297/4364/361/0/0 | 149 | 11830 | 1.55 | 0.00 | 4.28 | 3.79 | 3.37 | 1.17 | 1.33 | 1.49 |
| K=16 | 1197/8954/6886/2342/599/19/3 | 160 | 9693 | 1.64 | 0.00 | 3.84 | 3.35 | 2.93 | 1.31 | 1.50 | 1.71 |
| K=24 | 1542/9168/4801/2176/1601/578/134 | 145 | 11679 | 1.88 | 0.06 | 4.29 | 3.79 | 3.38 | 1.17 | 1.32 | 1.49 |
| K=32 | 1425/8726/6897/1873/456/435/188 | 168 | 8338 | 1.31 | 0.00 | 3.58 | 3.09 | 2.68 | 1.40 | 1.63 | 1.88 |
| K=48 | 1356/9202/5270/1733/1267/995/177 | 166 | 10769 | 1.59 | 0.00 | 4.12 | 3.62 | 3.21 | 1.22 | 1.39 | 1.57 |
| K=64 | 2226/10344/5105/1363/883/68/11 | 175 | 8017 | 1.30 | 0.00 | 3.44 | 2.95 | 2.53 | 1.46 | 1.70 | 1.98 |
| stratified_word | 3337/7590/4104/2900/1124/833/112 | 182 | 9595 | 1.32 | 0.00 | 3.85 | 3.35 | 2.94 | 1.31 | 1.50 | 1.71 |
| active_bal | 976/12470/6554/0/0/0/0 | 109 | 13224 | 1.86 | 0.76 | 4.44 | 3.94 | 3.53 | 1.13 | 1.27 | 1.42 |

**T=2**

| partition | passes 1/2/3/4/5/6/7+ (20k) | cross/phase | work ops | max/mean | idle | wall raw c1 | pre c1 | pre c4 | speedup raw | speedup pre c1 | speedup pre c4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| K=8 | 2553/8625/8594/147/81/0/0 | 93 | 14398 | 1.24 | 0.00 | 4.11 | 3.79 | 3.37 | 1.22 | 1.33 | 1.49 |
| K=16 | 3324/10419/4356/1716/111/74/0 | 116 | 12572 | 1.11 | 0.00 | 3.73 | 3.41 | 3.00 | 1.35 | 1.47 | 1.68 |
| K=24 | 2823/11899/4880/365/10/23/0 | 95 | 13346 | 1.22 | 0.00 | 3.87 | 3.55 | 3.14 | 1.30 | 1.41 | 1.60 |
| K=32 | 8159/4015/3438/2127/729/1302/230 | 118 | 16519 | 1.09 | 0.00 | 4.54 | 4.23 | 3.81 | 1.11 | 1.19 | 1.32 |
| K=48 | 4966/8309/4940/1506/201/76/2 | 114 | 11877 | 1.10 | 0.00 | 3.58 | 3.26 | 2.85 | 1.40 | 1.54 | 1.76 |
| K=64 | 5329/12132/2407/66/66/0/0 | 117 | 11194 | 1.08 | 0.00 | 3.40 | 3.08 | 2.66 | 1.48 | 1.63 | 1.89 |
| stratified_word | 5085/9132/1649/1958/1834/243/99 | 118 | 16438 | 1.16 | 0.00 | 4.52 | 4.20 | 3.79 | 1.11 | 1.20 | 1.33 |
| active_bal | 1121/18879/0/0/0/0/0 | 95 | 16732 | 1.22 | 0.00 | 4.52 | 4.20 | 3.78 | 1.11 | 1.20 | 1.33 |

**T=8**

| partition | passes 1/2/3/4/5/6/7+ (20k) | cross/phase | work ops | max/mean | idle | wall raw c1 | pre c1 | pre c4 | speedup raw | speedup pre c1 | speedup pre c4 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| K=8 | 865/10008/4434/4349/344/0/0 | 151 | 10357 | 2.85 | 0.78 | 5.13 | 4.32 | 3.91 | 0.98 | 1.16 | 1.29 |
| K=16 | 870/7215/7226/1270/2689/582/148 | 183 | 7790 | 2.13 | 0.74 | 4.83 | 4.02 | 3.61 | 1.04 | 1.25 | 1.39 |
| K=24 | 1024/10857/3613/1504/2151/719/132 | 189 | 7687 | 2.48 | 0.61 | 4.66 | 3.86 | 3.44 | 1.08 | 1.30 | 1.46 |
| K=32 | 720/9364/5886/2775/1132/94/29 | 191 | 6426 | 2.02 | 0.33 | 4.38 | 3.58 | 3.16 | 1.15 | 1.40 | 1.59 |
| K=48 | 1211/7157/7096/1969/1226/1150/191 | 190 | 7503 | 2.47 | 0.39 | 4.74 | 3.94 | 3.52 | 1.06 | 1.28 | 1.43 |
| K=64 | 1100/8102/7704/2120/867/91/16 | 202 | 5305 | 1.68 | 0.00 | 4.13 | 3.33 | 2.91 | 1.22 | 1.51 | 1.72 |
| stratified_word | 1639/8600/4892/2486/1760/462/161 | 200 | 6737 | 2.15 | 0.63 | 4.49 | 3.69 | 3.27 | 1.12 | 1.36 | 1.53 |
| active_bal | 745/7502/7755/3996/2/0/0 | 182 | 9047 | 2.33 | 0.76 | 4.92 | 4.11 | 3.70 | 1.02 | 1.22 | 1.36 |

Observations:

- The g192 optimum moved from K=32 (g320) to **K=64** at T=4: raw 3.44 s
  (1.46x), pre-elided 2.95 s (**1.70x**), commit4 pre-elided 2.53 s
  (**1.98x**). Work is 8,017 ops/cycle, max/mean 1.30, zero idle phases,
  174.8 cross activations/phase. Passes are 1/2/3/4/5/6/7+ =
  2226/10344/5105/1363/883/68/11.
- K=32 is close (pre 3.09 s / 1.63x, commit4 pre 2.68 s / 1.88x); K=48 is
  worse (pre 3.62 s / 1.39x). The K curve is not monotonic; K=64 is the best of
  the requested set. T=2 and T=8 also select K=64 (T=2 pre 3.08 s / 1.63x;
  T=8 pre 3.33 s / 1.51x). T=4 is the best thread count.
- Stratified word round-robin (K=1 word) is 3.35 s pre / 1.50x at T=4, worse
  than K=64; the contiguous active-balanced partition is 3.94 s pre / 1.27x.
- The g192 groups are smaller, so cross-slice traffic is higher than g320:
  K=64 T=4 has **3,835 cross-slice fields** (3,808 <=64-bit, 25 class-1,
  2 wide 138/1017) and 174.8 cross activations/phase, versus 1,950 fields for
  the contiguous T=4 partition and 142/3,169 for the g320 K=32 candidate. The
  unmodelled cache-line cost is the main reason the 1.70x/1.98x are optimistic.

| partition | cross fields | <=64-bit | class-1 | wide >128 | field reads |
|---|---:|---:|---:|---:|---:|
| K=64 T=4 | 3835 | 3808 | 25 | 2 | 9768 |
| K=64 T=2 | 2810 | 2784 | 24 | 2 | 6397 |
| K=64 T=8 | 4123 | 4096 | 25 | 2 | 11010 |
| contiguous T=4 | 1950 | 1943 | 5 | 2 | 5585 |

### 0.4 Selected owner map (published for M2)

- Rule: 64 contiguous runs by group id; run `r` -> slice `r % 4`. Run sizes are
  12-13 groups (795 = 27 x 13 + 37 x 12); slice group counts 199/199/199/198.
  Static ops per slice 31.7/31.7/31.4/31.7 k (1.1% spread).
- Files: `bench/mt/partitions.json` (T=2/4/8 owner arrays, `n_groups=795`),
  `bench/results/mt/owner_map_t{2,4,8}_k64.json` / `.txt` (top-level `owner`,
  directly passable), and `bench/results/mt/partition_sim.json`
  `final_candidates`.
- M2 integration: either copy `bench/mt/partitions.json` into the M2 worktree
  and use `--partition auto`, or pass an `owner_map_tN_k64.json` directly
  (it has a top-level `owner`). Passing `bench/mt/partitions.json` itself as a
  file to `--partition` does not work: its owner arrays are nested under
  `default` for the `auto` path.
- Owner SHA-256 (T=4, 795 bytes): `ddfdb34a86b0cd10421916761a383ed4ef20b77c8915c994c5861a51334590e6`.
- M2 should pass the **owner array**, not a K number: M2's
  `--partition blockcyclic` treats its argument as run *length*, while the M1
  scan's K is the number of runs. Use
  `--partition bench/mt/partitions.json` (or the owner JSON) so the two agree.
- Prediction (commit serial): raw 3.44 s (1.46x vs 5.024 s), pre-elided 2.95 s
  (1.70x); commit4: raw 3.03 s (1.66x), pre-elided 2.53 s (1.98x). G2
  (T=4 <= 3.4 s) is met with the pre-elision or a parallel commit; the raw
  serial-commit point misses by 1.3%. G3 is met against Verilator 7.01 s.
- Risk: the cross-edge cache-line cost is not in the wall; at 174.8
  activations/phase and 3,835 cross fields, one real cross-slice edge must be
  prototyped before M2 commits. A 5 ns/edge marginal cost adds 0.87 us/phase
  (~1.3 s over the image), which would erase the G2 margin.

Reproduce the g192 profile and scan:

```sh
# default model (byte-identical to the Stage 4b g192 model)
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 \
  --out out/mt/model_g192_default --dirty-regs --activation maskor
# profile model: maskor + value-change edges
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 \
  --out out/mt/model_g192_prof_maskor --dirty-regs --activation maskor \
  --profile-mt full
g++ -O3 -std=c++17 -I out/mt/model_g192_prof_maskor \
  out/mt/model_g192_prof_maskor/model.cpp bench/npc_main.cpp \
  -o out/mt/npc_g192_prof_maskor
taskset -c 9 env GSIM_MT_TRACE=out/mt/g192_trace_prefix_200k.bin \
  GSIM_MT_MODE=full ./out/mt/npc_g192_prof_maskor <image> 200000
taskset -c 9 env GSIM_MT_TRACE=out/mt/g192_trace_full_count.bin \
  GSIM_MT_MODE=count ./out/mt/npc_g192_prof_maskor <image> 2000000
taskset -c 9 python3 bench/mt/dag.py --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 \
  --out bench/results/mt/dag_g192.json
taskset -c 9 python3 bench/mt/sim_partition.py \
  --dag bench/results/mt/dag_g192.json \
  --full-trace out/mt/g192_trace_full_count.bin \
  --prefix-trace out/mt/g192_trace_prefix_200k.bin \
  --out bench/results/mt/partition_sim.json --sample 20000 --extended \
  --op-ns 0.1322 --pre-ns 111 --commit-ns 366
```

### 0.5 Cross-slice edge cost and corrected T=4 prediction

Microbenchmark: `bench/mt/cross_edge_bench.cpp`, run on cores 3,4,5,8 under
`bench.lock` (build lock held around the compile and the run), 3 reps median,
N = 1/10/50/175/500 edges per iteration for the pair, E=44 (176 edges/phase)
for the four-thread steady state. Raw data:
`bench/results/mt/cross_edge/{raw,summary}.csv`, correction:
`correction.json`.

| mode | per-edge ns | per-phase us (174.8 edges) | note |
|---|---:|---:|---|
| local single thread (hot) | 11.01 | 1.92 | fetch_or + exchange + field read, no cross core |
| pair same core (N=500) | 6.39 | 1.12 | producer fetch_or with a spinning consumer; consumer sees 1 mask |
| pair cross core (N=500) | **6.44** | **1.13** | same; cross-core field read not reached because the consumer starves |
| four-thread spread, E=44 | **14.66** | **2.58** | each thread produces 44 edges + drains once per phase; 4 slices |
| four-thread hot, E=44 | 9.88 | 1.74 | all producers target one slice (fewer lines, more inbox contention) |

The pair number is the producer's `fetch_or` throughput; it is a lower bound
because the consumer drains too slowly to read the field per edge. The
four-thread spread is the steady-state estimate that matches the K=64 owner
map (176 edges/phase, 4 slice threads, one drain per phase). The real design's
field footprint is 3,835 cross fields (larger than the 4x4 microbench), so
14.66 ns/edge is if anything optimistic.

Corrected T=4 (add `174.8 * edge_ns * 1.514e6` to the 2.95 s / 2.53 s
pre-elided walls):

| edge source | extra s | serial commit | speedup | 4-thread commit | speedup | G2 (3.4 s) |
|---|---:|---:|---:|---:|---:|---|
| pair cross 6.44 ns | +1.705 | 4.655 s | 1.08x | 4.238 s | 1.18x | no |
| four spread 14.66 ns | +3.879 | 6.829 s | 0.74x | 6.412 s | 0.78x | no |
| four hot 9.88 ns | +2.614 | 5.564 s | 0.90x | 5.147 s | 0.98x | no |

**The 1.70x/1.98x predictions do not survive the measured edge cost.** Even the
most optimistic (pair fetch_or only) correction gives 1.08x serial / 1.18x
commit4, i.e. a net loss against the 5.019 s single-thread model; the
four-thread steady state is 0.74-0.78x (slower than T=1). G2 is not met in any
case. G3 against Verilator 7.01 s is still met for the pair and the four-thread
spread (4.66/4.24 and 6.83/6.41), but the four-thread spread is marginal and
the GSIM advantage over T=1 is gone.

Consequence for M2: the current K=64 owner map is **not viable as-is** on this
host. The dominant cost is the cross-slice field/pending traffic, not the
barrier or the pass count (the barrier is 1.12 s; the edge traffic is
1.7-3.9 s). Batching the inbox alone does not remove the field line transfers;
M2 needs an order-of-magnitude reduction in cross-slice activity (coarser
slices with far fewer cross fields, or a different execution model), or should
stop. Before any further MT build, prototype one real cross-slice edge in the
generated g192 model and measure this same end-to-end cost; the microbench is a
lower bound.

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

| scheme | measured basis | verdict |
|---|---|---|
| **A level-synchronous + wave merge** | 90 levels; 115 waves at 320 ops/thread; 115 barriers/phase | dead: ~230 barriers/cycle, >76 s of barrier time |
| **B contiguous slices + fixed-point** | replay: 1.20x raw / 1.32x pre-elided at T=4 (5.07/4.63 s) | works, but leaves 76% idle-slice phases |
| **B' block-cyclic B (selected)** | replay: **1.51x raw / 1.70x pre-elided** at T=4 (4.04/3.60 s), 1.37x/1.45x T=2, 1.28x/1.51x T=8 | best measured; M2 partition |
| **C independent components** | 1 weakly connected component | no parallelism (<=1.0x) |
| D fine-grained wavefront (gates) | one-pass bound: 1.27x T=4, 1.44x T=8 | not better than B'; see section 10 |

**Selection: B with the block-cyclic K=32 partition at T=4**, not the
contiguous one. The measured expectation is 1.51x raw or 1.70x with the empty
pre settle elided, versus 1.20x/1.32x for contiguous. G3 is met; G2 (1.8x,
3.40 s) is missed by ~0.2 s in the optimistic pre-elided model and more once
the cross-slice cache traffic is charged, and the 1.6x point needs the
dedicated T=4 barrier to stay at or below 262 ns (300 ns gives 1.52x). Section
9 specifies the algorithm; section 9.7 adds the block-cyclic owner map. Section 10 lists what D would
need.

### 8.1 Top risks and mitigations

The g192 measurement in section 0.5 supersedes the estimates below: the
measured marginal cost is 6.4 ns/edge (pair fetch_or) to 14.7 ns/edge
(four-thread steady state), so 174.8 edges/phase costs 1.7-3.9 s and the
1.70x/1.98x predictions do not survive.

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
- Measured marginal cost on the g192 K=64 owner map: 6.4 ns/edge for the
  producer `fetch_or` pair, 14.7 ns/edge for the four-thread steady state;
  174.8 edges/phase adds 1.7-3.9 s to the 2.95/2.53 s walls (section 0.5).
  A batched inbox alone does not remove the field line transfers; M2 needs
  ~10x fewer cross-slice edges to keep the MT gain.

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
