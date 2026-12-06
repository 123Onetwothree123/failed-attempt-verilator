# MT measurement, correctness and benchmark tools

All scripts run from the worktree root.

| file | purpose |
|---|---|
| `trace_active.py` | parse `GSIM_MT_TRACE` binaries; emit pass/phase summaries |
| `dag.py` | independent group-DAG, level, fanout, field, partition analysis |
| `sim_partition.py` | replay contiguous / block-cyclic / stratified / hot partitions against the activation trace; predict wall |
| `barrier_bench.cpp` | spin / dissemination / condition-variable barrier microbench |
| `verilator_mt.sh` | build/run isolated Verilator `--threads N` variants |
| `common.py` | locks, core sets, `/usr/bin`-free timing helper, golden fields |
| `build_t1.sh` | frozen T=1 reference: `maskor` + g192, plain `-O3`, clang (Gate) or gcc |
| `check_mt.py` | 200k prefix + full golden check, bisect to the first bad cycle |
| `ab_mt.py` | fair interleaved prototype-vs-Verilator A/B by thread count |

Raw traces and models live under `out/mt/` (gitignored, ~600 MB):

- `out/mt/trace_prefix_200k.bin`: 200 k-cycle full-edge activation trace
  (217 MB).
- `out/mt/trace_full_count.bin`: full-image counter + eval/pair histogram
  trace (71 MB).
- `out/mt/model_prof/`: the `--profile-mt full` generated model.

`sim_partition.py --extended` adds the block-cyclic, stratified and hot owner
maps and writes `final_candidates` into the output JSON. `verilator_mt.sh`
builds with `NPROC_MAX=24` (the Makefile otherwise clamps `--threads` to
`nproc`), uses `build.lock` for builds, and wraps each timed round in
`bench.lock` with the per-T core set.

The current baseline is Stage 4b `maskor` + g192 (795 groups, 100 activity
words). The owner maps for T=2/4/8 are in `bench/mt/partitions.json`; the T=4
candidate is also `bench/results/mt/owner_map_t4_k64.json` / `.txt`. M2 should
consume the owner array, not a K number (M2's `--partition blockcyclic`
interprets its argument as run length). The g320 files are historical.

Regenerate the traces with the commands in `MT-DESIGN.md` section 13.
`bench/results/mt/` holds the summaries, barrier medians, partition
simulation and Verilator logs that the design numbers come from.

## M3 correctness and A/B

`build_t1.sh` regenerates `out/mt/model_t1` from the tracked g192 EIR with
`--dirty-regs --activation maskor --lazy-pre --commit-changed` (P7) and builds
the T=1 reference with `-O3 -std=c++17`.  `CXX=clang++` (default) writes
`out/mt/npc_t1` and `bench/results/mt/t1.build.meta`; `CXX=g++` writes
`out/mt/npc_t1_gcc` and `t1_gcc.build.meta`; `T1_SKIP_CODEGEN=1` reuses the
model.  The model source is compiler-independent and must stay
`model.cpp` sha `da14bec0...` (the script fails otherwise); the clang binary is
the P7 Gate build, gcc is the cross-check.

`check_mt.py` runs the 200k prefix and the full image, compares every G1 field
and, on a mismatch, bisects with the prototype's max-cycles argument to the
first divergent cycle and saves the expected/observed UART window.  The
Verilator NPC has no cycle limit, so prefix checks are prototype-only.

`ab_mt.py` runs all (simulator, T) points once per round in a fixed order,
one at a time, under `flock bench.lock -c 'taskset -c <cores> ...'`.  It records
wall/user/sys (timestamps taken after the lock is acquired), `wait4` RSS, UART
sha/bytes, cycles, halt PC/code, trap, exit, binary sha, `.text` and model
source bytes.  Runs with `wall/user > 1.15` or `user/wall > T + 0.15` are
retried; a point whose wall spread exceeds 3% is re-measured as a new
interleaved batch.  Verilator points are refused unless the build meta/log
declares the requested `--threads N` and the meta sha matches the binary.

Every prototype point must declare both P7 flags (`--lazy-pre`,
`--commit-changed`) in its build meta (`generator`, `flags` or `model_flags`)
or via `--p7-flags [TAG:]T=FLAGS`; otherwise the run is refused with exit 3.
`--skip-p7-check` is diagnostics-only.

Points can carry a tag, so clang and gcc T=1 (and their T=4 MT builds) can be
measured in one interleaved run: `--proto clang:1=out/mt/npc_t1 --proto
gcc:1=out/mt/npc_t1_gcc ...`.  The compiler is read from the matching
`*.build.meta` (or set with `--compiler TAG=CXX`) and is printed in every
table; speedups are against the same compiler's T=1.  Published references
default to clang 4.583 s and gcc 5.063 s (P6), with `--published NAME=SECONDS`
to override.

G1 also requires bit-identical T=8 runs.  That is a correctness check, not a
timing point: `check_mt.py --bin 8=PATH` runs the 200k prefix and the full
image once each, on all eight cores `3,4,5,8,9,10,11,12` under `bench.lock`
(fewer than eight cores is refused).  The T=8 wall is reported as a single
run, never as a 3-round median; `ab_mt.py` refuses multi-round T=8 unless
`--allow-t8-rounds` is given.  If M2 has no T=8 binary, G1 T=8 is uncovered.

## Final result

The bitmap phase ended negative: the best T=2 point (794+1 skew map) measured
**5.002 s = 0.780x** of clang P7 T=1 in the 3-round final A/B; K=64 poll is
0.359x and bitmap 0.335x.  MT is not published; see
`bench/results/mt/final/report.md`.  The sections below describe the harness
used.

## Final A/B for the bitmap design

The final objective is to ship the bitmap design's best thread count when it
reaches **>= 1.15x** against clang+P7 T=1 (G2 is withdrawn).  The final A/B is
one interleaved 3-round run, under an outer `build.lock` and an inner
`bench.lock`, after M2 freezes the binaries.

Accepted M2 inputs:

- `--proto [TAG:]T=PATH` for each binary (`clang`, `gcc`, `gcc-pgo` tags);
- `--proto-meta [TAG:]T=PATH` for a key=value `.build.meta` or JSON manifest
  (`binary_sha256`, `cxx`, `flags`/`generator`, `pgo`, `train_cycles`,
  `model`, `text_bytes`);
- `--proto-stats [TAG:]T=PATH` for `stats.json` or a model directory;
- `--p7-flags [TAG:]T=FLAGS` only when no meta records
  `--lazy-pre --commit-changed` (otherwise the run is refused);
- `--best-t N` to put the selected T in the main table and the others in the
  appendix.

The report gains a decomposition table (cross fields/pairs/classes, inbox
words/pad, exchange, fetch_or/RMW, pending line, barrier ns, passes/histogram;
aliases under `mt.*`, `counters.*`, `runtime.*`, `profile.*`) and a final
table with wall min/med/max, speedup vs T=1, speedup vs Verilator at the same
T, RSS, `.text` and golden.  At the best T it also compares GCC PGO + MT
against clang + MT: `>= 1.05x` marks PGO a release alternative, otherwise the
report says it is not >= 5%.

Example once the best T is T=4:

```sh
flock /home/abc/gsim-probe/build.lock bash -c '
  cd /home/abc/gsim-sv-proto-m3 &&
  python3 bench/mt/ab_mt.py --rounds 3 --best-t 4 \
    --proto clang:1=out/mt/npc_t1 --proto gcc:1=out/mt/npc_t1_gcc \
    --proto clang:4=<m2 clang t4> --proto gcc:4=<m2 gcc t4> \
    --proto gcc-pgo:4=<m2 pgo t4> --pgo gcc-pgo \
    --proto-meta clang:4=<meta> --proto-meta gcc:4=<meta> \
    --proto-meta gcc-pgo:4=<meta> \
    --proto-stats clang:4=<model_t4> --proto-stats gcc-pgo:4=<model_t4> \
    --verilator 4=out/mt/verilator/t4/npc_t4'
```

T=8 is a correctness-only single run:
`python3 bench/mt/check_mt.py --bin 8=PATH` (prefix + full once, eight
dedicated cores); no 3-round T=8 timing.

## Synthetic independent-bank benchmark (M4)

`bench/mt/synth/` is a separate, synthetic scaling test: 32 independent clocked
banks with no cross-bank edges, one group per bank (or g192 groups on bank
boundaries) and contiguous owner maps.  It isolates the MT execution model from
the NPC's dependency graph.  `bench/mt/synth/run.py` builds, checks bit-identical
outputs and times T=1/2/4/8; `SYNTH-MT.md` has the design and results.
