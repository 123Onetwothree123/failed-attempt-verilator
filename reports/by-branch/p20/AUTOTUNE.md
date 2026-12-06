# AUTOTUNE: P10 cost model and compile-time parameter search

Status: P10.  Branch base `e06d445` (P7 frozen model), merged onto master with
P8.  This document describes the opt-in `release/build.sh --autotune` path.
P10 did not change the default build; the historical text below uses
g192/`maskor`/`lazy-pre`/`commit-changed`.  P14b later moved the release
default to **g128 / settle-chunk 4** on the P14 casefold model (see
`P14B-REPORT.md`); the tuner's calibration and measurements here remain
g192 and were not re-fitted.

## What it does

Given one design IR (v1 IR, default `out/stage1/npc-n1.ir.json`), the tuner
chooses codegen parameters instead of assuming the NPC-tuned defaults.  The
default compiler flags are the release plain flags, `clang++ -O3 -std=c++17
-flto`; override with `--cxx-flags`:

1. build the default model (g192/maskor/lazy-pre/commit-changed) and measure
   a 200k-cycle prefix;
2. extract structural features and one pass profile for the default model;
3. score the feasible parameter pool with the cost model;
4. build, measure and golden-check 6-10 model candidates, always including
   `settle-chunk` 2 and 8 at the default fusion point (the model has no
   layout term and LTO can invert the chunk ranking);
5. run a full-image interleaved A/B for the best measured candidates;
6. keep a candidate only if it is bit-identical and at least 1% faster than
   the default; otherwise keep the default;
7. `confirm --rounds 15` re-runs the selected candidate and downgrades it to
   the default if the longer A/B is below 1%.

Holdout protocol: tuning uses the first 200k cycles.  The full-image A/B
includes the held-out segment (200k -> full); `autotune validate` additionally
measures the tail as `full - 200k prefix` for the default and one candidate,
and the other image is used as a transfer check.

`autotune.json` records the features, model, candidates, predictions,
measurements, selected binary/model and the reason.  A cache hit needs no
rebuild.

## Results (NPC, both images)

Tuning uses the first 200k cycles; the 200k -> full segment is held out.
Primary: `microbench-riscv64gc-npc.bin`, 1,510,403 cycles.  Variant:
`bench/data/microbench_variant_test4x.bin`, 1,685,195 cycles.  All binaries
are built with the release flags (`-O3 -std=c++17 -flto`) and pass the full
UART and 200k prefix goldens.

Each image ran 8 candidates; the default-fusion chunk2/chunk8 seeds are
always measured because the model has no layout term.  On the primary image
the 200k prefix ranked `64/4/8-g192-c8` first (0.5455 s); a 5-round full A/B
gave 0.9929x for it and 1.0093x for `64/6/8-g192-c8`; the 15-round
`confirm` reduced both to 0.9984x.  The seeded `64/6/8-g192-c2` (chunk2) was
not a top-2 finalist in that run, so it was confirmed separately: 1.0088x
over 15 rounds.  On the variant image the 5-round A/B for chunk2 gave
1.0220x; 15 rounds gave 1.0015x.  **No candidate reaches +1% on either
image, so the tuner keeps g192** (default, bit-identical).

The longer paired runs show why the screen is not enough.  `settle-chunk 2`
on plain LTO is +0.9-1.0% on the primary (1.0088x over 15 rounds; 1.0101x
pooled over 13 earlier rounds, bootstrap 95% 0.998-1.021) but only +0.4% on
the variant over 25 rounds (1.0043x, 1.000-1.014); a 3-round gate selected
it, a 5-round gate did not.  Paired
single rounds span 0.91-1.06x from code layout and host load, so the ~1%
differences are at the noise floor.  Use `--rounds 3` for the screen and
`confirm --rounds 15` before shipping a near-threshold choice.

Model error: the 6-point calibration holdout has 2.3% mean absolute error
(3.8% max, top-2 hit).  On the final LTO candidate sets the model ranks the
measured best #3 (primary) and #8 (variant): top-1 0/2, top-2 0/2.  The
five-term model has no layout term, so it can reduce the 210-point pool but
cannot make the final decision; the full A/B does that.

### BOLT (P11) does not stack

BOLT reorders the same hot settle blocks that the tuned `settle-chunk`
changes, so the two optimizations overlap instead of adding:

| build (primary image) | wall | vs plain g192 |
|---|---:|---:|
| plain LTO g192 | 3.961 s | 1.000x |
| plain LTO + BOLT g192 | 3.156 s | 1.259x |
| plain LTO + BOLT, `settle-chunk 2` | 3.166 s | 1.256x |

The chunk2 gain is +1.0% on the primary and +0.4% on the variant in plain
LTO, but only +0.4% on BOLT (primary: 15 paired rounds, 1.0042x, bootstrap
95% 0.997-1.017; variant: 5 rounds, 1.0038x, 0.991-1.006).  That is below the 1% gate and inside the per-round noise
band.  Conclusion: ship the P11 BOLT build; keep autotune as an opt-in tool,
but do not expect its gain on top of BOLT.

BOLT profiles are layout-specific.  Reusing the g192 profile on the chunk2
binary (whose settle loops have a different code size) produced a 0.784x
binary, 22% slower.  The release `--bolt` flow profiles the binary it just
built, so this is only a warning against sharing a profile across parameter
sets; `--autotune` and `--bolt` are mutually exclusive.

## Parameter space

| parameter | values | owner |
|---|---|---|
| `max-expr-ops` | 32, 64, 128 | `gen.eir.build` |
| `cost-budget` | 4, 6, 8 | `gen.eir.build` |
| `cost-max-fanout` | 4, 8 | `gen.eir.build` |
| group op cap | 128, 160, 192, 224, 256 | `gen.eir.group --cap-ops` |
| `settle-chunk` | 2, 4, 8 | `gen.eir.codegen` |
| `activation` | branch, maskor | `gen.eir.codegen` |
| `commit` | scan, candidates | `gen.eir.codegen` |
| `lazy-pre` | on, off | `gen.eir.codegen` |

The full grid is 3x3x2x5x3x2x2x2 = 2,160 points.  The tuner never builds
all of them.  It evaluates the fusion axis (7 points), the group-cap axis (5
points) and the codegen axis (6 points) separately with structural features,
combines their features for the full 210-point pool, and then builds only the
top 6-10 diverse candidates.

## Structural features

From the EIR, groups file and generated model:

- `M`, `F`, `n_fields`, `C`, `C_state`, `groups`, `active_words`,
  `model_bytes`;
- primitive op-class histogram (`and`, `or`, `add`, `mux`, `eq`, shift, ...)
  over every node expression and sink;
- width classes (<=64, 65..128, >128 bit) and `wide_ops`;
- per-group input field count, output field count, state input count and op
  count (min/median/max/mean).

## Dynamic features

From a `--pass-profile` build on the 200k prefix (not `perf`; this host has no
usable PMU):

- `A`: executed primitive ops per step;
- `exec`: group executions per step; `active_groups`: groups executed at
  least once;
- `checks`: settle word checks + bit checks per step (pre/post split);
- `changes`: register changes per step; `evals`: register evaluations per
  step (the commit scan length);
- `calls`: `settle()` calls per step; `chunk_calls`: settle chunk calls;
- `branches_est`: checks + group executions + commit candidates.  This is a
  codegen count, not a hardware branch-miss counter.

## Model

Per-step time:

```
T_step = c0 + c_op*A + c_field*changes + c_check*checks
           + c_commit*commits + c_call*calls
```

with `commits = changes` for producer-side commit (`--commit-changed`) and
`commits = evals` for the old scan.  Coefficients are fitted by
non-negative least squares on measured 200k-prefix points.  Branch activation
is penalised by the measured Stage 4b 1.14x factor because the five-term model
has no branch-miss term.

A second, structural fit predicts `A` and `checks` from the static features,
so candidates that were not built can be ranked.  It is explicitly
"ranking-only": the prefix measurement is always the primary screen.

Calibration points: the P7 fusion sweep (9 points), the group-cap curve
(g64..g320, 8 points) and the codegen lever curve (lazy/commit/chunk/
activation, 8 points), all on the frozen P7 defaults, clang `-O3`, 200k
prefix.  Holdout points are reported separately.  The model is calibrated on
non-LTO `-O3`; the autotune A/B uses the release `-flto` flags on both sides,
a constant ~0.5% offset that does not change the ranking.

## Budget and cache

- Default budget: 600 s (`--budget S`) of autotune work; lock waits caused by
  other experiments are excluded from the budget and reported separately.
  At expiry the tuner stops and keeps the default.  PGO training is not in
  this budget.
- Cache root: `out/p10/cache/` (override with `P10_CACHE`).  A second run
  with the same IR, image kind, budget and model coefficients is a
  `autotune.json` cache hit; use `--force` to remeasure.
- Keys: EIR cache by v1-IR sha + fusion params; groups by EIR sha + cap;
  model by EIR sha + groups sha + full codegen param hash; binary by model.
- `autotune.json` is written under `$OUT/autotune/` (default
  `out/release/autotune/`).

Builds use `flock /home/abc/gsim-probe/build.lock -j2`; timing uses
`flock /home/abc/gsim-probe/bench.lock` with `taskset -c 17`.  A timed run is
discarded if `wall/user >= 1.15` or the UART golden differs.

Concurrency: the tuner takes `/home/abc/gsim-probe/autotune.lock` for the
whole process and refuses to start (exit 3) if another `p10_autotune` is
alive.  Each timed helper takes `bench.lock` exactly once, with a 600 s wait;
locks are never nested, and a re-entry raises instead of self-deadlocking.
Do not wrap the command in an outer `flock`.  On this host, builds and timed
runs were additionally wrapped in `/home/abc/gsim-probe/memguard.sh` (8 GB
build, 6 GB run); peak child RSS was 144 MB and the lowest MemAvailable seen
was 8 GB.

## Usage

```sh
# default g192 build (unchanged)
./release/build.sh

# autotune, 10 minute budget, primary image
./release/build.sh --autotune --budget 600

# second image
AUTOTUNE_KIND=variant ./release/build.sh --autotune

# re-check a selected candidate with more rounds
python3 bench/p10_autotune.py confirm --out out/release/autotune --rounds 15

# explicit inputs
AUTOTUNE_IR=/path/to/design.ir.json \
AUTOTUNE_IMAGE=/path/to/image.bin \
AUTOTUNE_CYCLES=1685195 \
AUTOTUNE_GOLDEN=<uart sha256> \
./release/build.sh --autotune
```

`--autotune` is single-thread only and does not run PGO.  The selected model
and binary are copied to `$OUT/model` and `$OUT/npc`, so the rest of the
release flow is unchanged.

## Known failure modes

- **No PMU.** Branch/cache miss terms are absent; activation changes are
  handled by a fixed measured factor, not a fitted branch coefficient.
- **Prefix vs full image.** The 200k prefix ranks candidates; the full-image
  A/B is the decision.  A candidate that wins the prefix but not the full
  image is rejected (this already happened with P7-F hot-group ordering and
  again here: `settle-chunk 2` won the variant prefix by 2.4% but the full
  image by only 0.6-1.1%).
- **Sub-1% noise.** A single paired round on this host spreads 0.91-1.06x
  because the 9 MB generated model is layout-sensitive.  A 3-round A/B is
  enough to reject a clear regression, not to certify a 1% win.
- **Workload-specific PGO.** The autotuner never trains PGO; a profile from a
  different image can change the optimum.
- **Codegen-time cost.** EIR/group/model regeneration dominates on large
  designs; the budget guard may fall back before all candidates are built.
- **Designs unlike the NPC.** Coefficients are calibrated on the NPC; the
  structural model is a ranker, not a portable absolute-time predictor.
- **Group cap granularity.** The cap is an op cap; a design with no natural
  cut near the cap can make several caps equivalent.

## Cache hit

A second `run` with the same IR, image kind, budget and model coefficients
returns the existing `autotune.json` in under 5 seconds.  Use `--force` to
remeasure.  The measured warm-cache autotune (8 candidates, cached builds)
is about 30 s plus the final A/B.
