# P5 program: release-level polish and multi-image validation

Status: complete. Final base: `597f6ac` (P7 default model + P6 compiler
cross-validation). Worktree `/home/abc/gsim-sv-proto-p5`, branch `p5`.
No new algorithm, no upstream/PR. Correctness must remain bit-identical.

## Final scope

After P6/P7 the program was narrowed to three deliverables:

1. Fair Verilator baseline: rebuild the Verilator-generated C++ model with
   `clang++ -O3` and report both prototype-vs-Verilator-GCC and
   prototype-vs-Verilator-clang ratios, plus GSIM.
2. Multi-image validation: primary microbench, `microbench_variant_test4x`,
   and a CoreMark image; correctness plus interleaved A/B for clang plain and
   GCC PGO.
3. Release package: reproducible build/run scripts, compiler- and
   flag-labelled benchmark tables, known limitations.

## Baseline

- Model: g192 groups (`out/eir/npc.groups.g192.json`), `maskor`,
  `--lazy-pre --commit-changed`.
- Plain release: `clang++ -O3 -std=c++17`.
- Backup: `g++ -O3 -std=c++17` with 200k-cycle profile-generate/use.
- Model source sha256 `da14bec0...`; clang `.text` 1,017,687 B.

## Gate

- Verilator clang fair baseline measured.
- All tested images correctness PASS; no regression over 3%.
- Release package builds and passes end-to-end.
- Result: clang 2.565x / PGO 3.342x vs Verilator clang on the primary image;
  2.501-2.612x / 3.240-3.510x on the other two images.

## P5-A layout work (measured, dropped)

Field/register heat profiling and hot/group-cluster ordering were implemented
and A/B tested on the older g192 base. Best combined order measured about
+1.8% (forward +2.13%, swapped +1.54%); alignment and hot-only variants were
below 1% or negative. P6 subsequently measured field-width compaction, huge
pages, prefetch and group reorder as negative, and showed the field arrays are
already L1-resident. The layout code and binaries were not carried into the
release. Raw rounds are under `bench/results/p5/layout*`.

## Method

- Builds: `flock /home/abc/gsim-probe/build.lock`; benchmark trials hold
  `bench.lock` for the whole trial.
- Timings: `taskset -c 7`; discard/retry any run with `wall/user >= 1.15`.
- All ratios are interleaved medians from one trial; absolute wall drifts about
  1% between trials.
