# P11 status: BOLT post-link optimization

Branch `p11`, worktree `/home/abc/gsim-sv-proto-p11`, base master `3a1f501`
(model source `da14bec0...`, plain LTO 3.889 s / PGO+v3 2.927 s reference).
No upstream/PR work. Measurement: core 19, `bench.lock`, `wall/user < 1.15`;
builds `build.lock`, `-j2`.

## Environment

- `llvm-bolt` 23.1.5 (also tried 23.1.3/23.1.4 from the Arch archive: same bug).
- `perf` 7.3.7 installed with `sudo pacman -S perf`; `perf record` works as
  root. `cycles:u` resolves to the software `task-clock:u` event on this host
  (no hardware PMU / no branch-stack support), so `perf2bolt -ba` (basic IP
  samples, no brstack) is the only usable profile source.
- BOLT **instrumentation mode does not work** on this build: JITLink rejects
  `RequestGOTAndTransformToPCRel32GOTLoadRelaxable` for every x86-64 binary
  (PIE, non-PIE, static, hello-world). Rewriting relaxable GOTPCREL relocations
  to plain GOTPCREL did not help. Instrumentation is therefore skipped; every
  BOLT result below uses perf2bolt fdata.

## Results so far (full microbench, 1,510,403 cycles, UART matches)

| build | wall s | vs plain | `.text` B | profile |
|---|---:|---:|---:|---|
| plain clang `-O3 -flto` | 3.866 (5 rounds) | 1.000 | 1,004,785 | -- |
| BOLT, 1 run / 4 kHz samples | 3.687 | 1.037 | 469,862 hot + 563,962 cold | 15k samples |
| BOLT, 1 run / 50 kHz | 3.278 | 1.187 | 576,306 + 455,782 | 210k samples |
| BOLT, 6 runs / 50 kHz | 3.075 | 1.256 | 613,727 + 413,823 | 1.26M samples |
| **BOLT, 15 runs / 50 kHz** | **3.040 (5 rounds)** | **1.270** | **622,640 + 404,343** | **3.19M samples** |
| PGO+v3 | 2.87-3.01 | 1.32 | 1,433,305 | -- |
| PGO+v3 + BOLT (15 runs) | 3.303 (3 rounds) | 0.890 vs PGO | 656,374 + 455,022 | 2.37M samples |

PGO + BOLT is a 10% regression and does not stack. BOLT block reordering alone
(`-reorder-blocks=ext-tsp`), blocks+split, and blocks+split+hfsort all regress
PGO by 10-12%; the PGO profile quality reported by BOLT is 100% CFG
discontinuity, unlike plain (17%). PGO remains the fastest single build.
A full-run PGO control (instead of the 200k prefix) was 1.007x in 5 rounds
(below 1%, not kept), and BOLT on it still regressed to 0.893x, so the
prefix/full profile mismatch is not the cause.

Plain BOLT component screen (2 rounds, same baseline):
block reorder only 1.269x, split only 1.145x, function reorder only 1.013x,
full blocks+split+hfsort 1.257x (3.03 s), cdsplit 1.271x, ICF 1.259x,
cdsort 1.254x, no function reorder 1.210x, reg-reassign 1.232x.  A direct
3-round A/B against the full candidate puts every component variant at
0.996-1.002x: block reordering carries almost the whole win, split adds a
little, function reordering/ICF/alignment are noise.  Keep the full recipe
(`-reorder-blocks=ext-tsp -reorder-functions=hfsort -split-functions
-split-all-cold`).

## Cross-image

Variant image `bench/data/microbench_variant_test4x.bin` (golden `9a43e64a...`),
10 full runs at 50 kHz = 2.42M samples.  On microbench:
micro-trained BOLT 1.269x, variant-trained BOLT 1.261x (transfer keeps 99% of
the gain).  On variant: micro-trained 1.266x, variant-trained 1.259x.  Training
image barely matters; the layout win transfers both ways.  CoreMark5 (different
workload, golden `ee94ccc0...`): micro-trained 1.283x (14.63 -> 11.40 s),
variant-trained 1.263x; the win is workload-shape broad, not microbench-specific.

## Release

`release/build.sh --bolt` implemented and validated end-to-end (15 runs,
2.94M samples): `out/release-bolt/npc` is 3.075 s vs 3.960 s plain in a
3-round screen (1.281x, golden), matching the hand-built candidate.  It
relinks with `-Wl,--emit-relocs`, uses `BOLT_DATA` or records `TRAIN_IMAGE`,
then applies BOLT; default path unchanged.  Keep the sparse BOLT output
as-is; `strip` destroys the sparse hole and does not change `.text`.

## Notes

- A P10 autotune job self-deadlocked holding `bench.lock` (nested `Locks(
  BENCH_LOCK)`: `ab_full` is called inside `with Locks(BENCH_LOCK)` and itself
  locks the same file on a second fd).  Fixed on `p10`: nested locks raise,
  every wait is capped at 600 s, and a process-wide `autotune.lock` allows
  one tuner.

## P10: cost model and compile-time autotune (opt-in, negative on wall)

Branch `p10`, base `e06d445` merged with P8 release `3a1f501` and P11 BOLT.
`release/build.sh --autotune [--budget S]` reduces a 210-point codegen
parameter pool with the model, screens 8 candidates on a 200k prefix, and
decides the top two on a full-image A/B plus a 15-round `confirm`.  The
default path is unchanged; `--autotune` and `--bolt` are mutually exclusive.

- Model: 5-term NNLS, out-of-sample mean 2.3% / max 3.8%; top-1 0/2 and
  top-2 0/2 on the LTO candidate sets, so it only reduces the pool.
- Primary: best confirmed 1.0088x (chunk2, 15 rounds); variant: 1.0015x.
  No image reaches 1%; both are non-regressing and bit-identical.  Default
  g192 stays.  The 3-5 round screen can show +1-2% from host noise; only
  `confirm` counts.
- BOLT does not stack: plain+BOLT is 1.259x, but chunk2 on top of BOLT is
  only 1.0042x primary / 1.0038x variant.  Ship BOLT; keep autotune as a
  tool.
- Autotune work 120.6 s primary / 132.8 s variant, under the 600 s budget;
  lock waits reported separately.  Peak child RSS 541 MB (perf2bolt), 144 MB
  (npc); minimum MemAvailable 8 GB.
- Artifacts: `AUTOTUNE.md`, `P10-PROGRAM.md`, `P10-REPORT.md`, tools in
  `bench/p10_*.py`, raw JSON in `bench/results/p10/`.
