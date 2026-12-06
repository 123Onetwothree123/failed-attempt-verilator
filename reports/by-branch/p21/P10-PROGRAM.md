# P10 program: calibrated cost model and compile-time autotuning

Date: 2026-12-06. Owner: P10 lead. Base: master `e06d445` (P7 frozen model:
g192 groups, `maskor`, `lazy-pre`, `commit-changed`; clang `-O3` 3.8809 s).
Worktree `/home/abc/gsim-sv-proto-p10`, branch `p10`.

Goal: turn the existing hand-swept codegen parameters into a reproducible
compile-time autotuner.  Input is one EIR + design IR; output is a parameter
choice, a measured model and a budgeted log (`autotune.json`).  No new codegen
algorithm; no default behaviour change.

## 1. Parameter space

All parameters already exist in the product path:

| group | parameter | values | stage |
|---|---|---|---|
| fusion | `max-expr-ops` | 32, 64, 128 | EIR build |
| fusion | `cost-budget` | 4, 6, 8 | EIR build |
| fusion | `cost-max-fanout` | 4, 8 | EIR build |
| grouping | group op cap | 128, 160, 192, 224, 256 | group |
| codegen | `settle-chunk` | 2, 4, 8 | codegen |
| codegen | `activation` | branch, maskor | codegen |
| codegen | `commit` | scan (`--no-commit-changed`), candidates | codegen |
| codegen | `lazy-pre` | on, off | codegen |

Full grid is 3x3x2x5x3x2x2x2 = 2,160 points.  We never build all of them.
Default = `64/6/8`, g192, chunk 4, maskor, candidates, lazy-pre.

## 2. P10-A cost model

### Features

Structural (EIR + groups + model source, no execution):

- `M`, `F`, `fields`, `C`, `C_state`, `groups`, `active_words`, `model_bytes`;
- primitive op-class histogram (`add`, `and`, `mux`, `eq`, shift, ...),
  including tree ops inside every node and sink;
- width classes: class 0 (<=64 bit), class 1 (65..128), class 2+ (>128),
  and `wide_ops` = ops whose result width exceeds 64;
- per-group input field count and output field count (distinct field ids
  read from outside the group / written by the group), plus median/max.

Dynamic (200k prefix, from `--pass-profile` counters, never `perf`):

- `A` = executed primitive ops / step;
- `active_groups` = groups executed at least once / total, and
  `exec` = group executions / step;
- `checks` = (word checks + bit checks) / step, split pre/post;
- `changes` = register changes / step; `evals` = register evaluations / step;
- `calls` = settle calls / step and chunk calls per settle;
- `branches` (codegen estimate) = word checks + bit checks + group
  executions + commit candidates per step.  No PMU exists on this host.

### Model

```
T_step = c0
       + c_op      * A
       + c_field   * changes
       + c_check   * checks
       + c_commit  * commits
       + c_call    * calls
```

`commits` is the producer candidate list length (reg changes after P7) or the
dirty-reg scan length (before P7), whichever the candidate uses.  Fit is
non-negative least squares on measured per-step time; fall back to ordinary
least squares if NNLS is unavailable.

### Calibration data

Existing, already measured points:

- P7 fusion sweep: 9 points (default, m32/m128/m256, b4f8/b8f8, b6f4/b4f4/b8f4),
  200k prefix, clang `-O3`, with static `M/F/fields/groups`, `A`, `exec`.
- Stage 4b group rescan: g64/g96/g128/g192/g256/g320 prefix screen, with
  `groups`, `C`, `A`, checked/active groups for g192/g320.
- P7 lever points: lazy-pre on/off, commit scan/candidates, chunk 8/16/25/100,
  activation branch/maskor, dispatch chain/switch/goto.  These calibrate the
  check/call/commit coefficients.

Hold out 2-3 points (at least one fusion point and one group point) from the
fit.  If out-of-sample error >20%, the model is declared "ranking only": it
may order candidates but must not be used for absolute time or to skip the
prefix measurement.  Top-1/top-2 hit rate is computed on the held-out points.

## 3. P10-B autotuner

`release/build.sh --autotune [--budget SECONDS]`, default budget 600 s:

1. Build/get the default model and measure its 200k prefix once (baseline).
2. Extract structural features for the whole feasible grid by generating only
   the **groups** file and feature JSON, not the model (cache by EIR sha +
   parameter hash).  If even that is too slow, restrict to one fusion point
   per (budget, fanout) and the five group caps.
3. Score the grid with the static model, keep 6-10 candidates by predicted
   time with a diversity rule (at least two fusion settings, two group caps,
   two codegen settings).
4. For each candidate:
   - cache key = sha256(EIR sha, groups sha, param dict);
   - codegen (no PGO) + clang `-O3` compile (under `build.lock`, `-j2`);
   - 200k prefix isolated on the assigned core under `bench.lock`, golden
     checked, `wall/user < 1.15` or retry;
   - build the `--pass-profile` variant only for the top 3 after this screen
     and read exact dynamic features.  (Cheap A/exec for all candidates is
     derived from the profile model if budget allows; otherwise only prefix
     wall is used for the first cut.)
5. Refit/apply the dynamic model, take the top 2 by predicted full time, run
   full NPC + 3 interleaved A/B rounds against the default (golden checked).
6. Select the best candidate only if it is >=1% faster than default and
   bit-identical; otherwise return the default g192 config.
7. Write `autotune.json`: EIR sha, budget, elapsed, feature vectors, grid,
   candidates, model coefficients, predicted vs measured prefix and full
   time, selection reason, cache hits, failure modes.

Budget guard: if elapsed exceeds the budget at any step, stop, keep the
default, and record `fallback: budget`.  A candidate that fails golden or
compile is dropped and recorded.

Cache layout: `out/autotune/cache/<key>/` holds groups, model source, binary,
features, prefix result.  A second run on the same design and parameter set
must be a cache hit and take <5 s (excluding a requested full A/B).

Does not change default behaviour: without `--autotune`, `release/build.sh`
keeps the exact g192/maskor/lazy-pre/commit-changed path.

## 4. P10-C validation

Two images: `microbench-riscv64gc-npc.bin` (primary) and
`bench/data/microbench_variant_test4x.bin` (variant 4x).

- Autotuned config must not regress either image vs the hand default;
  at least one image must be >=1% better.
- Every timed binary passes the 200k prefix golden and the full UART/cycles
  golden; bit-identical output is required.
- Record model prediction error on held-out points and top-1/top-2 hit rate
  (hit = selected candidate contains the measured best in the screened set).

## 5. P10-D documentation

`AUTOTUNE.md`: parameter space, feature definitions, model, calibration
points, budget rules, cache key/layout, failure modes, `release/build.sh
--autotune` usage.  `release/build.sh` gains only the opt-in flag.

## 6. Measurement protocol

- Timing exclusively under
  `flock /home/abc/gsim-probe/bench.lock -c 'taskset -c 17 ...'`.
- Builds under `flock /home/abc/gsim-probe/build.lock`, `-j2`.
- Discard any timed run with `wall/user >= 1.15`; retry.
- Stop if `free -g` available < 6 GB; keep workspaces in `/home`.
- Correctness: 200k prefix sha `1d40202d...`; primary full UART sha
  `0a299bbf...` (1,510,403 cycles); variant full UART sha `9a43e64a...`
  (1,685,195 cycles).

## 7. Gates and time box

- Two images: autotuned >= hand default on both, >=1% on at least one.
- Model top-1 >=50%, or top-2 catches the best when top-1 misses.
- Total autotune <=10 min excluding PGO training.
- Time box: 3 days.  Deliverables committed on `p10`, `STATUS.md` updated.

## 8. Work order

1. Feature extractor + dynamic profile parser; default feature dump.
2. Fit on existing P1/P3/P7/P8 points; out-of-sample report; decide whether
   the model is decision-capable.
3. Minimal autotune loop on the primary image; cache and budget guard.
4. Second image + full A/B; gate and report.
5. Docs and final commit.
