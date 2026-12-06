# P18 status

Date: 2026-12-06. Branch `p18`, worktree `/home/abc/gsim-sv-proto-p18`,
base `3a1f501` (frozen model `da14bec0...`: g192, 795 groups, 5,201 fields,
100 active words, 25 `settle_cN`). Model source and all defaults unchanged.

## State: complete; verdict is structural

P18-A/B/C are measured. The host has no usable hardware PMU (Hyper-V:
`perf stat -e cycles` -> "No supported events found"; APERF/MPERF read 0),
so counters come from TSC timing, cachegrind (exact Ir, simulated caches and
branches) and an 11-configuration cost regression (R^2 = 0.987). All
benchmarks under `flock bench.lock`, `taskset -c 12`, `wall/user < 1.15`.

Headline numbers (200k prefix / full image):

| quantity | value |
|---|---:|
| TSC cycles per step (native) | 7,790 |
| core cycles per step (inferred @5.15 GHz) | 13,060 |
| instructions per step | 27,244 |
| L1i misses per step | 2,642 (9.5%) |
| code fetched per step | 165 KB |
| branch mispredicts per step | 234 (11.0%) |
| L1d misses per step | 153 |
| DRAM code/data misses per step | ~0 |
| IPC (TSC / core) | 3.2 / 1.9 |
| phase split pre / commit / post | 0.10% / 3.21% / 95.67% |

Independent `perf record -e cpu-clock` IP sampling (11K samples) gives the
same picture: c0 12.4%, c21 9.6%, c2 9.5%, c4 9.1%, c20 8.4%, c24 6.2%,
c6 5.6%, commit 3.08% (TSC probe: 3.21%).

Attribution (instruction share, cachegrind, 30k-step window): op expressions
56.6%, activation word ORs 14.2%, reg candidate compare+append 7.7%, field
compare+store 5.2%, word/group scanning 3.4%, commit 1.8%, other/line-0
11.0%.  A cost fit over 11 configurations,
`0.113*Ir + 2.73*L1i + 3.51*Bcm` TSC cycles/step (RMSE 0.8%), identifies
marginal costs; the measured BOLT delta anchors the layout share at ~20%
(92% of the BOLT saving is fewer L1i misses).

The P10 `c_op` 13% is a marginal regression coefficient, not a share; a 13%
op time share would need ~17 ops per core cycle. Op evaluation is ~57% of
retired instructions and a large share of time.

## Ablation ledger

| item | measurement | action |
|---|---|---|
| settle chunk count 25 -> 13 / 50 / 4 / 1 | 0.9996x / 1.0011x / 0.9817x / 0.9278x | no; call cost <0.1% |
| activity word width 8 -> 32/64 | bound: word checks 1.2% Ir, 2.7% L1i | below 5% gate, not built |
| scan order (heat reorder) | 0.9686x | worse |
| commit: candidate vs direct scan | 0.8855x | candidate list is worth 11.5% |
| field layout | P8-D -0.95% | already negative |
| activation batching | P8-B +1.1% isolated, absorbed by LTO | no further |
| compiler -O2 / -Os / -Oz | 1.0055x / 0.9719x / 0.9524x | no |
| **BOLT layout** (P11 recipe, own build) | **1.2495x prefix, 1.2450x full** | **only >=5% lever** |

BOLT full-image A/B: 4.083 -> 3.279 s, 3 rounds, UART golden. Cachegrind:
Ir -2.2%, L1i misses -24.8%, mispredicts -5.7%; hot/cold text 616K/411K.

Verdict: no codegen change. Ship the P11 BOLT recipe (or the P8 PGO+v3
build); the structural fixed cost is the issue+fetch cost of a large
scattered op stream, and layout is the only measured large lever.

## Memory

- `memguard.sh 8` on every build, `memguard.sh 6` on every benchmark,
  `-j1`/`-j2` only, one job at a time. Observed minima while our jobs ran:
  8 GB available for builds (guard waited once at 7 GB), >=6 GB for benches.
- Peak RSS: model build (`clang++ -O3 -flto`) 499,556 KiB; full NPC run
  136,124 KiB. Available fell to 2 GB only while another agent's CoreMark5
  job held the bench lock; our memguard-gated jobs did not start below
  their thresholds.
- No P18 `perf.data`/`fdata` remains under `/tmp`; the perf report summary is
  committed at `bench/results/p18/perf_report.txt`.

## Artifacts

`P18-REPORT.md`, `bench/p18_{bench,rr,probe,annotate,freq}.py`,
`bench/p18_micro.c`, `bench/results/p18/` (JSON/text summaries; large
cachegrind and UART files ignored). Generated models/binaries under
`out/p18/` (not committed).

## Next

If layout work continues, combine BOLT with the PGO profile (P11 reports
they do not stack fully) or source-level hot/cold splitting of `settle_c*`.
No further codegen fixed-cost item is worth prototyping on this design.
