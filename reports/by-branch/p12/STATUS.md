# P12 status: execution-layer spike

Date: 2026-12-06. Branch `p12`, worktree `/home/abc/gsim-sv-proto-p12`,
base master `3a1f501`. Cores 21/22; builds under `build.lock`, timing under
`bench.lock` (core 22).

## State: complete; all three paths negative

Final write-up in `P12-REPORT.md`. Frozen default is unchanged: `--measure-mux`
and `--lazy-arm-max-ops` both default off, and the default generator output is
byte-identical to `3a1f501` (`cmp` on `model.cpp` + `model.h`).

| item | result | action |
|---|---|---|
| D1-A arms lazy? | **yes**: 1.000 arms/exec at all 34,035 executed sites | no "compute both arms" waste |
| D1-A eager arm-only nodes | 18.59% of A (3,661 ops/step); single-use same-group 6.49% | prototyped as D2-A |
| D2-A lazy arm (`--lazy-arm-max-ops 256`) | prefix **+1.1%** (23 rounds, 18>1), full NPC **0.0%** (5 non-LTO + 11 LTO rounds), `.text` -0.19%, UART golden | **not shipped** (default-off artifact) |
| D1-B support | 194 nodes / 0.35% of ops with ≤6-bit support; group mean 29 leaves | D2-B skipped (<5%) |
| D1-C narrow packing | 80.6% of ops ≤8 bit but operands are not packed lanes; layout change already -20.4% (P8-D) | D2-C skipped (structurally unsupported) |

Ceiling argument: op evaluation is ~13% of step time (P10 `c_op` × A), and
wasted ops are 18.6% of A, so a perfect per-node lazy model is ≤2.3% wall.

## Artifacts

- `P12-PROGRAM.md`, `P12-REPORT.md`.
- `bench/p12_census.py` (D1 static), `bench/p12_ab.py` (alternating A/B).
- `gen/eir/codegen.py`: `--measure-mux --measure-nodes`, `--lazy-arm-max-ops`
  (both default off).
- `bench/results/p12/`: `census.json`, `arm_only.json`, `mux_200k.txt`
  (40,564 counter lines), `ab-*/`, `full-la256/`, `ctl-ref-ref/`.
- Models/binaries under `out/p12/` (not committed; cleaned after the report).
