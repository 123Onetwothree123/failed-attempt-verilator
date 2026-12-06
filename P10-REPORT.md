# P10 report: calibrated cost model and compile-time autotune

Date: 2026-12-06. Owner: P10 lead. Base: master `e06d445` (P7 frozen model),
merged with P8 release configuration `3a1f501` (plain `clang++ -O3 -flto`,
release PGO `clang PGO + x86-64-v3`). Worktree
`/home/abc/gsim-sv-proto-p10`, branch `p10`.

Status: **negative on the strict wall-time gate; default g192 stays.**  The
best candidate is `settle-chunk 2`, which is +0.9% on the primary and +0.4%
on the variant after pooling 25 paired rounds; both are below the
pre-registered +1% threshold, and the confidence intervals include 1.000.
The cost model is within the pre-registered error bound, but its top-2
ranking fails on the LTO candidate sets.  The autotune tool, cache, budget
guard and `release/build.sh --autotune` integration are delivered as opt-in;
without the flag the release path is unchanged.

## 1. Model

Per-step time fitted by non-negative least squares over 25 measured
200k-prefix points (9 P7 fusion, 8 group caps, 8 codegen levers) on the
frozen P7 codegen and clang `-O3`:

| term | coefficient |
|---|---:|
| constant | 2.298 us/step |
| `c_op` (A) | 0.0167 ns/op |
| `c_check` (checks) | 0.3591 ns/check |
| `c_commit` (commits) | 0.5631 ns/commit |
| `c_call` (calls) | 0.1819 ns/call |

Training: 25 points, relative RMSE 2.7%, max 10.6% (b8f4, the known
prefix/full outlier), R^2 0.60.  The constant is 2.30 of 2.70 us/step;
variable terms move only 5-15% over the feasible grid.

Structural two-stage predictor for unbuilt points (A and checks from
`F`, `groups`, `F/groups`, `active_words`, `F/C`): A error 1.7%, checks
error 1.9% over the calibration data.

### Out-of-sample

Six-point holdout (g160, g256, m32, b8f4, lazy-off, chunk16):
mean absolute error **2.3%**, max **3.8%**, all within 20%.
Top-1 misses (chunk16 is 0.05% from default), **top-2 hits**.

After adding the LTO candidate measurements the holdout error remains
2.3% mean / 4.0% max.  The model is a usable absolute predictor at the
2-4% level but **not a decision-capable ranker below 1%** under LTO.

## 2. Autotune runs

Two images, 200k-cycle prefix screen, 6-10 candidates, top-2 full NPC A/B.
Compiler = release plain `clang++ -O3 -std=c++17 -flto`, core 18, every
timed run under `bench.lock`, `wall/user < 1.15`.

### Primary (`microbench-riscv64gc-npc.bin`)

Default prefix 0.5509 s.  Eight candidate points plus the seeded
chunk2/chunk8 points.  Measured best prefix: `64/4/8-g192-c8` at
0.5455 s (1.0041x).  Top-2 full A/B, plus the forced `settle-chunk 2` seed:

| candidate | 5-round full speedup | longer confirmation |
|---|---:|---:|
| `64/4/8-g192-c8` (budget4/fanout8, g192, chunk8) | 0.9929 | 0.9984 (15) |
| `64/6/8-g192-c8` (default fusion, g192, chunk8) | 1.0093 | 0.9984 (15) |
| `64/6/8-g192-c2` (default fusion, g192, chunk2) | 0.9994 | **1.0088 (15)** |

Pooling the earlier 10-round `settle-chunk 2` A/B with the fresh 15-round
confirmation gives **1.0088x** on 25 paired rounds (95% interval
0.93-1.05, one 0.91 outlier), below the +1% gate.  Selected: **default
g192** (0.5509 s prefix; full ~3.89-4.00 s depending on host load).

### Variant 4x (`bench/data/microbench_variant_test4x.bin`)

Default prefix 0.5839 s (prefix UART sha `1fca1af5...`, 50 B; this differs
from the primary prefix golden).  Measured best: `64/6/8-g192-c2` at
0.5723 s (1.0002x).  Top-2 full A/B:

| candidate | 5-round full speedup | longer confirmation |
|---|---:|---:|
| `64/6/8-g192-c2` (default fusion, g192, chunk2) | 1.0220 | **1.0037 (15)** |
| `64/4/4-g160-c8` | 1.0023 | - |

The 5-round `+2.2%` was host noise.  Pooling the earlier 10-round
`settle-chunk 2` A/B with the 15-round confirmation gives **1.0043x** on 25
paired rounds (95% interval 0.95-1.04).  Selected: **default g192**
(full ~4.37 s).

### Model top-k on the final candidate sets

| image | measured best | model rank of measured best | top-1 | top-2 |
|---|---|---|---:|---:|
| primary | `64/4/8-g192-c8` | #3 | no | no |
| variant | `64/6/8-g192-c2` | #8 | no | no |

Top-1 **0/2**, top-2 **0/2**.  The differences among the top candidates are
0.3-1%, inside the measurement noise and not represented by the five-term
model; the model has no code-layout term for the LTO chunk-size inversion.
The model is therefore **not usable for the final decision**, only for the
initial 210-point pool reduction.  This is a measured negative for the
model's decision gate.

## 3. Holdout protocol

- Tune on the first 200k cycles.
- Held-out segment = full image minus the 200k prefix.  For the primary
  candidate `64/4/8-g192-c8`, one clean 3-round block gave tail 1.0116x and
  full 1.0099x; the 15-round full confirmation gave 0.9984x.  The seeded
  chunk2 candidate gives tail 1.0020x and 1.0088x over 15 full rounds on
  the primary; its variant 15-round full is 1.0015x.  The tail check
  therefore does not show a 1% win, and it shows no regression beyond
  noise.
- Transfer: the primary candidate measured on the variant image gives
  **0.9962x** (0.4% slower, within noise); it does not transfer as a win.
  (The reverse transfer run was blocked by another experiment holding
  `bench.lock`; it is not needed for the negative result.)

## 4. Gate

| gate | result |
|---|---|
| two images no regression | **PASS** (all confirmed candidates within 0.4% of default) |
| at least one image >=1% | **FAIL** (pooled best 1.0088x primary, 1.0043x variant) |
| model top-1 >=50% or top-2 hit | **FAIL** (0/2 top-1, 0/2 top-2) |
| model out-of-sample error <=20% | **PASS** (2.3% mean, 3.8% max) |
| autotune <=10 min excluding PGO | **PASS** (work 120.6 s primary, 132.8 s variant; confirm adds ~90 s) |
| correctness bit-identical | **PASS** (prefix/full UART and cycle golden on every timed run) |

**Negative result by the pre-registered +1% gate.**  Keep
g192/maskor/lazy-pre/commit-changed with release plain `clang -O3 -flto`.
The `settle-chunk 2` effect is small (+0.4-0.9% pooled, one 0.91 outlier,
95% intervals crossing 1.00) and layout-sensitive; it is not strong enough
to adopt.  This is consistent with P8-B: `-flto` absorbs most of the codegen
gains that exist on the non-LTO build, and P8-C/D show the remaining
structural levers are also redundant or negative under LTO.


### BOLT does not stack

P11's post-link BOLT pass is the stronger optimization and it does not stack
with the tuner: both reorder the same hot settle blocks.

| build (primary image) | wall | vs plain g192 |
|---|---:|---:|
| plain LTO g192 | 3.961 s | 1.000x |
| plain LTO + BOLT g192 | 3.156 s | 1.259x |
| plain LTO + BOLT, `settle-chunk 2` | 3.166 s | 1.256x |

The chunk2 candidate that looked ~+1% on plain LTO is +0.42% on BOLT
(primary, 15 paired rounds, 95% 0.997-1.017) and +0.38% (variant, 5 rounds,
0.991-1.006): below the gate and inside the noise.  Both BOLT binaries keep
the UART and prefix goldens, and the build reproduces P11's win
(3.96 -> 3.16 s, 1.259x).

BOLT data is per-layout: reusing the g192 profile on the chunk2 binary
(different settle-loop code size) produced a 0.784x binary, 22% slower.  The
release `--bolt` flow profiles the binary it just built, so this is only a
warning against sharing a profile across parameter sets.  For the same
reason `--autotune` and `--bolt` are rejected together: pick BOLT (the 1.26x
win) or the tuner, not both.

## 5. Cache, budget, failure modes

- Structural feature cache: EIR by v1-IR sha + fusion params; groups by EIR
  sha + cap; model by EIR sha + groups sha + full parameter hash; binary by
  model + compiler flags.
- Re-running the same design/params: `autotune.json` cache hit in <5 s
  (`--force` remeasures).  Warm-cache autotune with 8 candidates: ~30 s plus
  the full A/B.
- Budget: 600 s of autotune work by default; lock waits caused by other
  experiments are excluded and reported (`lock_wait_s`).  At expiry the
  tuner stops and keeps default.
- Failure modes found: (a) `-flto` inverts or absorbs sub-1% codegen
  differences; (b) the cost model has no layout/function-size term, so it
  misranks chunk2/chunk8; (c) 200k-prefix and full-image rankings disagree
  at the 1% level; (d) shared-host contention produces 1-2% outliers, so the
  final decision needs 15-round confirmation, not the 3-5 round screen.

- Locking: `ab_full` owns `bench.lock`; an older call path wrapped a second
  `flock` around it and self-deadlocked on a second fd, holding the lock for
  every other benchmark.  The tuner now refuses nested locks, caps each wait
  at 600 s, takes a process-wide `autotune.lock`, and refuses to start while
  another `p10_autotune` is alive; it is never wrapped in an outer `flock`.
- Memory and concurrency: builds are `-j2`, one build/benchmark at a time;
  BOLT and timed runs ran behind `memguard.sh` (8 GB build / 6 GB run).
  Peak child RSS was 541 MB (`perf2bolt`), 144 MB (`npc`), 135 MB
  (`llvm-bolt`); the lowest MemAvailable seen was 8 GB.  `perf.data` and
  `fdata` are deleted as soon as each BOLT run finishes.

## 6. Release integration

`release/build.sh --autotune [--budget S]` is added as an early opt-in exit:
it runs the tuner, then copies the selected model and binary to
`$OUT/model` and `$OUT/npc`.  The default path is byte-for-byte the P8
release path.  The tuner keeps the default when no candidate clears +1%.
`AUTOTUNE.md` documents the parameter space, model, budget, cache and
failure modes.

## 7. Artifacts

- `P10-PROGRAM.md`, `AUTOTUNE.md`, this report.
- `bench/p10_features.py`, `bench/p10_model.py`, `bench/p10_autotune.py`.
- `bench/results/p10/`: calibration (fusion, caps, levers, LTO), fitted
  model, LTO sweep, primary/variant autotune JSON, 15-round A/B, validations.
- `release/build.sh --autotune` integration.
- Branch `p10`, base `e06d445`, merged with P8 release `3a1f501`.
