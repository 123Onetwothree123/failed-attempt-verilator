# N4 status: Stage 1 benchmark + correctness harness

Branch `n4-bench`, worktree `/home/abc/gsim-sv-proto-n4`.
This file is the N4 workstream status; the lead's integration status lives on
`master`.

## Delivered

- `bench/stage1.py` -- one-command evaluator: codegen + compile + full-image
  run (1 round) or interleaved Verilator/GSIM/prototype A/B (N rounds), golden
  UART/checksum/halt/cycles checks, profile counters, `results.json` +
  `report.md`.
- `bench/stage1_check.py` -- re-verify an existing results directory against
  the golden values without rebuilding (`--require-raw` also rehashes raw UART).
- `bench/stage1_compare.py` -- gate table (wall, speedup vs Verilator, cycles,
  UART sha, A, C, M, `.text`) for two or more stage1 results.
- `bench/results/stage1/base/` -- committed copy of the calibration
  `results.json` / `report.md` (raw logs stay in `out/stage1/base/`, which is
  gitignored).

## Calibration baseline (Stage 0 IR)

Command (exactly):

```
cd /home/abc/gsim-sv-proto-n4
python3 bench/stage1.py --ir out/stage0.ir.json --out out/stage1/base \
    --rounds 1 --cap 35 --label stage0-base
```

Input: `out/stage0.ir.json`, the pruned G1 IR (F=137,836 ops, v1, 0
unsupported). Image sha256 `36410da9d61b5a913e50c83902e47eda4e43f7ee0101c29179c9b164e2eb9ea9`
(30,456 B).

Exact result (one run, `taskset -c 2`, cap 35):

| metric | value |
|---|---:|
| status | **PASS** |
| wall | **24.171 s** (user 24.064 s, sys 0.060 s) |
| speedup vs Verilator (Stage 0 ref 13.911 s) | **0.58x** |
| cycles | 1,510,403 |
| UART | 513 B, sha256 `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e` |
| UART checksum (FNV-1a 64) | `201d82f4a3363350` |
| halt | pc `0x80003aa6`, code 0, GOOD trap |
| model source | 12,439,164 B (1 `*.cpp`) |
| sim `.text` | 2,071,721 B |
| max RSS | 137,188 KiB (~134 MiB) |

The expected calibration was ~24.8 s / 0.56x. The measured 24.171 s is within
the Stage 0 observed spread (24.200-25.453 s over 3 interleaved rounds; this
host measured 24.13-25.01 s across N4 runs), so no flag/taskset difference was
found. Same compiler flags `-O3 -std=c++17`, same image, pinned to CPU 2.

## Baseline Stage 1 metrics (same IR, cap 35)

| metric | value |
|---|---:|
| F flat ops | 137,836 |
| M materialized nodes | 15,510 |
| C cross-group edges (real count) | 67,650 (DP self-reports 0) |
| groups / avg / max | 4,698 / 29.21 / 35 |
| A active ops/cycle | 12,689.84 |
| G groups checked/active per cycle | 926.56 / 437.00 |
| profile ops evaluated | 19,166,776,745 |
| profile groups checked/active | 1,399,478,892 / 660,048,093 |

The A/G counters come from a separate `gen.codegen --profile` build compiled
with `-DGSIM_PROFILE`; that run is also checked for identical UART/halt/cycles.
Its counters reproduce the Stage 0 profile exactly (A ~12,690, G 926/437).

A 3-round interleaved A/B smoke on the same IR (reused build) gave
Verilator 13.747 s, GSIM 3.143 s, prototype 25.011 s -> **0.55x**, all
candidates bit-identical.

## Golden values checked

- UART 513 bytes, sha256 `0a299bbf...b76e5e`
- FNV-1a UART checksum `201d82f4a3363350`
- halt PC `0x80003aa6`, halt code 0, GOOD trap
- cycles `1,510,403`

Every check is mandatory; the full image is never shortened and the IR is
never pruned or have side effects dropped by this tool.

## How to invoke (N1/N2/N3 and lead)

Absolute paths work from any cwd; `--workspace` selects the worktree whose
`gen/` and `bench/` are used (default: the worktree containing stage1.py).

Quick single measurement (full-image correctness included):

```
python3 /home/abc/gsim-sv-proto-n4/bench/stage1.py \
    --ir /abs/path/candidate.ir.json --out /abs/path/result-dir \
    --workspace /home/abc/gsim-sv-proto-n4 --rounds 1 --cap 35
```

Reuse an existing build in the same `--out` directory (`--reuse-model` skips
codegen/compile when model and binary are up to date; the reuse stamp records
the IR sha256, cap and profile mode, so a different IR or cap rebuilds):

```
python3 bench/stage1.py --ir out/opt/npc.ir.json --out out/stage1/n1 \
    --reuse-model --rounds 1
```

Full gate (3 interleaved rounds on CPU 2):

```
python3 bench/stage1.py --ir /abs/path/candidate.ir.json \
    --out /abs/path/gate-dir --rounds 3 --cap 35
```

Verify an existing results directory without rebuilding:

```
python3 bench/stage1_check.py /abs/path/gate-dir --require-raw
```

Gate table across results:

```
python3 bench/stage1_compare.py out/stage1/base out/stage1/n1 out/stage1/gate
```

Exit codes: 0 = PASS, 1 = golden mismatch/FAIL, 2 = usage or resource error.
On any mismatch the raw stdout/stderr/UART files under `--out` are kept.

## Timeout policy

- `--timeout` (default **300 s**) is the per-simulator-run limit passed to
  `run_one`/`run_ab`. A valid full-image run is ~25 s, so a >10x overrun is
  already a failure.
- The interleaved A/B invocation has a fixed **900 s** outer limit.
- On timeout the whole descendant process tree (including NPC children that
  `run_one` starts in their own session) is SIGKILLed, so the build lock is
  released.
- A timeout is a **correctness FAIL**: `stage1.py` exits nonzero,
  `results.json` records `status: FAIL` with the failing golden checks
  (`timed_out: true`, exit code -9), and the raw stdout/stderr/UART files
  under `--out` are preserved.

## Resource rules

All codegen/compile/NPC steps run under
`flock /home/abc/gsim-probe/build.lock`; builds are a single `g++` with no
parallel make; each run is pinned with `taskset -c 2`; the tool refuses to
build with < 6 GiB available; one NPC job at a time.
