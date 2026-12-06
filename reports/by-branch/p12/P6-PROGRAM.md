# P6 program: compiler / codegen / memory levers

Date: 2026-12-06. Owner: P6. Base: `b033698` (Stage 4 maskor,
plain `-O3` 5.2517 s / 2.397x Verilator). Worktree
`/home/abc/gsim-sv-proto-p6`, branch `p6`.

Scope: exhaust the compiler, code-layout and state-storage levers on the
frozen Stage 4 model. Each item is an independent A/B; keep only measured
gains >= 1%; correctness must be bit-identical on the full NPC image.

## Baseline model

- `out/stage4/gate/model`, generated with
  `--groups out/eir/npc.groups.g320.json --cap 320 --dirty-regs --activation=maskor`.
- Regenerated model is byte-identical to the Stage 4 gate model
  (`model.cpp` sha `fe2bcd7c...`, `model.h` sha `8439439d...`).
- 4,332 field-array entries, 518 groups, 65 active words (8 bits/word),
  17 settle chunks, `.text` 1,406,383 B, source 8,769,374 B.

## Constraints

- Builds: `flock /home/abc/gsim-probe/build.lock`, `-j2`, on P6 cores
  (9/10) or otherwise under the shared build lock.
- A/B and timing: whole-trial `flock /home/abc/gsim-probe/bench.lock`,
  `taskset -c 9`; discard any run with `wall/user >= 1.15`; stop if
  `free -g` available < 6 GB.
- Correctness: full image UART sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  `HIT GOOD TRAP`, 1,510,403 cycles, 415,168 instructions; 200k prefix sha
  `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- Any candidate that breaks correctness or regresses plain wall by > 1% is
  reverted immediately.
- No theoretical commits: each item needs a clean isolated A/B.

## Items

### P6-A compiler comparison (first)

1. GCC 16.2.1 `-O3` (baseline) vs clang 23 `-O3`, plus `-mllvm` tuning only
   if the plain clang result is in range.
2. GCC PGO: `-fprofile-generate` -> 200k-cycle training run of the same image
   -> `-fprofile-use -fprofile-correction`.
3. Clang PGO: `-fprofile-instr-generate` -> 200k-cycle training ->
   `llvm-profdata merge` -> `-fprofile-instr-use`.
4. Record compile wall/CPU, `.text`, max RSS, full-image wall and
   correctness. Plain and PGO winners are reported separately (PGO is
   workload-specific).

### P6-B BOLT

`llvm-bolt` / `perf2bolt` / `perf` are not installed and there is no
package/network path in this worktree; record as unavailable and skip. No
other post-link layout tool is substituted.

### P6-C field-width compaction (second)

Census of the 4,332 field-array entries (not registers):

| stored bits | entries | current bytes | packed bytes |
|---|---:|---:|---:|
| <= 8 | 3,954 | 31,632 | 3,954 |
| 9-16 | 34 | 272 | 68 |
| 17-32 | 71 | 568 | 284 |
| 33-64 | 238 | 1,904 | 1,904 |
| 65-128 | 32 | 512 | 512 |
| > 128 | 3 | 216 | 216 |
| total | 4,332 | 34,604 | 6,938 |

Plan: give class-0 fields a per-entry storage width (uint8/uint16/uint32/
uint64) chosen from the IR width, keep the compute type `uint64_t`, and keep
the `maskor` change test exact. Registers stay at their current width for
this item (T=1 only; MT compatibility is the MT line's call). Measure wall,
RSS, `.text`. Expected small because the arrays are only ~34 KB, but the
census and measurement are required.

### P6-D huge pages and prefetch

- `madvise(MADV_HUGEPAGE)` on field/activity/register state (one contiguous
  state arena if needed), A/B separately.
- `__builtin_prefetch` of the next group's field indices at settle chunk
  entry; A/B separately.

### P6-E code layout

- Reorder group dispatch inside each settle chunk by measured group
  activation probability (hot first and hot last are separate A/Bs).
- `__attribute__((hot))` on `step`/`settle_c*` and `cold` on commit slow
  paths / side-effect sinks; section placement only, no data-layout change.

### P6-F vectorization

- `-fopt-info-vec` census of the GCC build: which loops/expressions
  vectorize today.
- Try explicit SIMD/`#pragma omp simd` only where the census shows parallel
  narrow-field batches; measure. Expected small.

## Gates

- Per item: keep only >= 1.0% isolated wall gain with identical output.
- Cumulative: plain best portable compiler >= 3% over Stage 4 `-O3`; PGO
  result reported separately.
- Time box: 3 days.

## Reporting

Per item: wall (median, min/max, rounds), RSS, `.text`, compile wall/CPU,
correctness. Final: best plain and PGO build configurations, keep/revert
ledger, branch/commit. `STATUS.md` is updated at each milestone.
