# P1 status: activity profiling / P2 gate

Updated: 2026-12-05. Branch `p1-profile`, worktree
`/home/abc/gsim-sv-proto-p1`, base master `793067e`.

## State

**Complete. Verdict: NO-GO for P2 (intra-group sub-cone activation).**
P1-PROFILE.md is the report; this file is the command/number index.

- Baseline reproduced on core 3: prefix UART `1d40202d...`, full UART
  `0a299bbf...`, A 25,082, G 194.7/103.7, full wall 6.0963 s (isolated,
  3 interleaved rounds). The host-absolute number is not compared to
  Stage 2's 5.924 s.
- Instrumentation is opt-in in `gen/eir/codegen.py`; the default model source
  is byte-identical to the frozen Stage 2 build (`cmp`).
- Node instrumentation is bit-identical on the 200k prefix and full image.
- Measurement-only gated prototype (`--gate-nodes`) is bit-identical on both
  and is **1.807x slower** (11.0169 s vs 6.0963 s full; 1.625x prefix).

## Headline numbers

| item | value |
|---|---:|
| A (baseline) | 25,081.9 ops/cycle |
| A_cons, P2-correct closed seeds | 20,619.2 ops/cycle |
| active-op reduction | **17.8%** (gate needs >= 20%) |
| A_cons/A | 0.822 |
| mean n_eval / mean n | 0.761 |
| ops-weighted eval ratio | 0.822 |
| entries evaluating all nodes | 62.1% |
| groups with mean ratio > 0.9 | 362 / 518 |
| skipped op mix | 95.3% cheap, 3.9% arith, 0.4% shift, 0.4% cmp |
| output drivers (8 named) | 5.47 ops/cycle = 0.022% of A |
| phase split pre/commit/post | 1.78% / 9.36% / 88.85% |
| phase instrumentation overhead | +1.45% |
| gated prototype full wall | **+80.7%** |
| gated prototype prefix wall | +62.5% |

Optimistic direct-seed bound (not correct with stack locals): A_cons 14,589,
41.8% reduction, n_eval/n 0.528, 23.6% full entries. Recorded in
`bench/results/stage3/p1/optimistic_forward_only.json`.

## Commands

All timed runs: `flock /home/abc/gsim-probe/build.lock taskset -c 3 ...`,
with `experiments/p1/timed.py` enforcing the isolation and
`wall/(user+sys) <= 1.15` checks.

```sh
# instrumentation builds
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 --out out/stage3/base \
    --dirty-regs
python3 -m gen.eir.codegen ... --out out/stage3/phase --dirty-regs \
    --profile-phases
python3 -m gen.eir.codegen ... --out out/stage3/pnodes --dirty-regs \
    --profile --profile-nodes
python3 -m gen.eir.codegen ... --out out/stage3/gate --dirty-regs \
    --gate-nodes

# isolated runs (example)
GSIM_PROFILE_DUMP=out/stage3/profile/full4 \
  python3 experiments/p1/timed.py --rounds 1 -- \
  out/stage3/npc_pnodes IMAGE --uart-out out/stage3/uart.bin

# cost calibration: g64/g128/g192/g256/g320 profile builds, 3 interleaved
# rounds; microbenchmark; phase A/B; ablation and gated prototype.
python3 experiments/p1/analyze.py
```

## Artifacts

- Report: `P1-PROFILE.md`.
- Instrumentation: `gen/eir/codegen.py` (`--profile-phases`, `--profile-nodes`,
  `--gate-nodes`, `--ablate-groups`; defaults unchanged).
- Harness/analysis: `experiments/p1/timed.py`, `experiments/p1/analyze.py`,
  `experiments/p1/microbench.cpp`.
- Result artifacts (small, committed):
  `bench/results/stage3/p1/`:
  `full.nodes.csv`, `full.groups.csv`, `full.summary.json`,
  `phase.phases.json`, `phase_ab.json`, `calibration_groups.json`,
  `ablation_hot_groups.json`, `ablation_zero_out_groups.json`,
  `output_liveness.json`, `optimistic_forward_only.json`, `analysis.json`,
  `gate_full_timing.json`, `gate_prefix_timing.json`,
  `microbench_run{1,2,3}.csv`.

## Calibration notes

- Group-cap fit is ill-conditioned (`corr(A,G) = -0.973`):
  3-parameter `c_op = 0.0888 ns`, no-intercept `c_op = 0.1577 ns`,
  ablation actual-A delta `c_op = 0.172-0.177 ns`. Use 0.16 as the best
  single value, 0.09-0.18 as the range.
- Microbench: ordered `if` with burst8 masks saves 5.2 ns/entry at p=0.5
  (c_test 0.26 ns); random masks lose 22 ns/entry (c_test 1.77 ns).
  `while`/ctz is slower than ordered `if` in every case.
- Skip-group ablation is not usable: omitting 8-16 hot groups or all 76 groups
  with no cross-group comb consumers removes 78-99.9% of A because the groups
  are control/state-critical. Naive wall per skipped static op (1.64 ns) is
  invalid; actual A delta gives 0.172-0.177 ns/op.

## Next

P2 should be cancelled per the 20% rule and the measured 1.8x regression.
If the program still wants a sub-cone experiment, the only untested variant is
persistent group locals (violates "no new fields"), which removes the
producer closure but not the cheap-op or dispatch costs. No further P1 work.
