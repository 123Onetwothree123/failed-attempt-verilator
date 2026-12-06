# Status

## M5 release integration (branch `m5-release`)

Worktree `/home/abc/gsim-sv-proto-m5`, branch `m5-release`, based on master
`18185f7` (P5 final; MT integration/report commit `50eb191` is an ancestor).
Only `release/*`, `RELEASE.md`, `MT-REPORT.md` and this file changed;
`gen/eir/codegen.py` and the T=1 behaviour are untouched.

### Changes

- `release/build.sh`: added `--threads N` (validated 1..8, default 1),
  `--partition FILE` and `--pin LIST`. T=1 keeps `$OUT/model` / `$OUT/npc`,
  the same codegen arguments and the same compile line. T>1 writes
  `$OUT/model_tN` / `$OUT/npc_tN`, adds `--threads N --mt-absorb poll`,
  links `-pthread -latomic`, and stamps the model with its threads/partition
  so a stale MT model is regenerated. NPC T=2 defaults to
  `bench/mt/owner_map_t2_skew.json` (least-bad, not a speedup point); T>2
  defaults to `auto` with a note that T=4 is unverified. Missing owner-map
  files warn and fall back to `auto`.
- `release/build.sh --pgo --threads N`: profile-generate with the T=N binary,
  train it on `TRAIN_IMAGE`/`TRAIN_CYCLES` using `TRAIN_CPUS` (or `--pin`
  when it names enough CPUs; defaults 3,4 / 3,4,5,8 / 8-core set), profile
  dir `$OUT/pgo-profile-tN`, then `-fprofile-use` rebuilds the same path.
  T=1 keeps `$OUT/pgo-profile` and `TRAIN_CPU`.
- `release/run.sh`: added `--pin LIST`, which exports `GSIM_MT_PIN`; the
  caller still supplies the core set with `taskset`. The single-thread path
  is unchanged.
- Docs: `release/README.md`, `release/benchmark.md`,
  `release/known-limitations.md`, `RELEASE.md` and `MT-REPORT.md` now present
  MT as opt-in, keep the 0.780x NPC negative result, and add the same-thread
  Verilator table plus sections 9/10.

### Verification (this branch)

```sh
BUILD_LOCK=/home/abc/gsim-probe/build.lock ./release/build.sh --threads 1 --regenerate
# model.cpp da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398
# npc      b5bf25fdeefe92b5c7ef1b36d5b979faad7ff17d7453681d06e58cd2db9a2149
# .text 1,017,687 B

BUILD_LOCK=/home/abc/gsim-probe/build.lock ./release/build.sh --threads 2
# model_t2/model.cpp 4c036d75... (merged codegen + skew map, --mt-absorb poll)
# npc_t2 16b35455..., .text 1,049,879 B

flock /home/abc/gsim-probe/bench.lock -c \
  'taskset -c 7 ./release/run.sh out/release/npc IMAGE \
     --uart-out /tmp/npc_t1.uart --golden bench/data/stage2_golden_uart.bin \
     --cycles 1510403'
# PASS, 3.911 s wall, UART 0a299bbf...

flock /home/abc/gsim-probe/bench.lock -c \
  'taskset -c 3,4 ./release/run.sh out/release/npc_t2 IMAGE \
     --pin 3,4 --uart-out /tmp/npc_t2.uart \
     --golden bench/data/stage2_golden_uart.bin --cycles 1510403'
# PASS, 4.939 s wall, user 9.762 s, UART 0a299bbf..., 1,510,403 cycles

BUILD_LOCK=/home/abc/gsim-probe/build.lock OUT=/tmp/opencode/m5-pgo \
  TRAIN_CPUS=3,4 ./release/build.sh --pgo --threads 2
# builds /tmp/opencode/m5-pgo/npc_t2 (GCC PGO, T=2) and trains with the same
# T=2 binary; a single golden run also passed (4.965 s, not a gate number)
```

IMAGE is the primary
`microbench-riscv64gc-npc.bin`. T=1 source and binary are byte-identical to
the frozen release; the T=2 run is in the expected ~5.0 s band. No 3-round MT
gate was rerun (time); the published MT numbers are unchanged in
`MT-REPORT.md`.

## M3 status: MT correctness and fair A/B (historical)
# M4 status: synthetic independent-bank MT scaling

Branch `m4-synth`, worktree `/home/abc/gsim-sv-proto-m4`, base `50eb191`
(master, already contains the MT codegen).  Goal: show whether the MT execution
model itself can exploit design parallelism, independent of the NPC.

**Positive.**  `bench/mt/synth/` generates 32 independent clocked banks
(one 32-bit register and 1024 combinational levels per bank, 40,960 primitive
ops/cycle, one group per bank, zero cross-slice fields) and builds the T=1/2/4/8
models from it.  On 100,000 cycles, all T produce the same every-64 output XOR,
the same FNV-1a hash over every output on every cycle, and the same final XOR.

| T | cores | median wall | speedup | efficiency |
|---|---|---|---|---|
| 1 | 3 | 0.7636 s | 1.00x | 1.000 |
| 2 | 3,4 | 0.4420 s | 1.73x | 0.864 |
| 4 | 3,4,5,8 | 0.2675 s | **2.85x** | 0.714 |
| 8 | 3,4,5,8,9,10,11,12 | 0.2485 s | 3.07x | 0.384 |

T=4 clears the 2.5x target.  A g192 grouping (224 groups, op cap 192 at bank
boundaries, 192 intra-slice cut edges, still zero cross-slice fields) gives
2.83x / 3.15x at T=4/8.  T=8 is limited by a roughly constant per-cycle
barrier/commit cost (~0.6/0.8/1.5 us at T=2/4/8), not by imbalance or
cross-slice fields; a 1536-level variant (61,440 ops/cycle) raises T=8 to 4.02x
and T=4 to 3.09x.  Without `GSIM_MT_PIN` T=8 is bimodal from worker migration;
the runner pins worker `q` to the `q`-th allocated core.

Artifacts: `bench/mt/synth/{gen_synth.py,synth_main.cpp,run.py,README.md}`,
results in `bench/results/mt/synth/` (plus `g192/` and `levels1536/`), analysis
in `SYNTH-MT.md`.  Builds under `build.lock` on cores 3,4,5; timing under
`bench.lock`; the runner stops below 6 GB available.

# M3 status: MT correctness and fair A/B

Branch `m3-bench`, worktree `/home/abc/gsim-sv-proto-m3`.  Base was `2b54e60`
(an early M1 snapshot); this branch now merges `origin/master` through
`ed41747` (P7 `--lazy-pre` + `--commit-changed`) and `defbe40` (P6 compiler
cross-validation), `origin/mt-lead` (`MT-PROGRAM.md`) and `m1-design` through
`0ef63ab` (g192 measurements, corrected Verilator baseline, T=4 barrier,
cross-slice edge cost).  The only code conflicts were in
`gen/eir/codegen.py`: resolved by keeping both M1's `--profile-mt`
measurement option and P7's new flags; with the P7 flags the merged generator
reproduces `out/p7/g192/def` byte-for-byte (`da14bec0...`), so the resolution
is behaviour-neutral.  The P6/P7 merges otherwise conflicted only in this
status file.

The Verilator binaries under `out/mt/verilator/` are copies of M1's corrected
builds (sha256 matches `bench/results/mt/verilator/t*.build.meta`):
T=2 `dcd5fc90` (`--threads 2`), T=4 `139869b7` (`--threads 4`, 45 mtasks),
T=8 `de59e5e7` (`--threads 8`, 93 mtasks).  T=1 is the original single-thread
binary `387dc87b`.

## Delivered

| item | path | state |
|---|---|---|
| frozen T=1 reference build | `bench/mt/build_t1.sh` | clang (Gate) and gcc (cross-check), source-sha guarded |
| shared lock/core/timing/golden helpers | `bench/mt/common.py` | complete |
| 200k prefix + full golden checker with bisection | `bench/mt/check_mt.py` | complete |
| fair interleaved A/B, JSON + report | `bench/mt/ab_mt.py` | tagged points, M2 meta/stats, best-T table, PGO release check |
| self-check raw runs | `bench/results/mt/{check-self-p7,ab-self-p7-prefix,ab-self-p7-full}` | committed |
| M2 golden checks | `bench/results/mt/{check-m2-t1-clang,check-m2-t1-gcc,check-m2-t2-clang,check-m2-t2-gcc}` | committed |
| T=1 build meta | `bench/results/mt/{t1,t1_gcc}.build.meta` | committed (clang / gcc) |
| final negative-result report | `bench/results/mt/final/report.md`, `results.json` | committed |
| tool documentation | `bench/mt/README.md` | updated |

## Final result: negative (2026-12-06)

**MT is slower than its own T=1; do not publish MT; keep the T=1 model.**
The best T=2 point (M2's 794+1 skew owner map) was measured in a 3-round
interleaved A/B against clang P7 T=1, outer `build.lock` + inner `bench.lock`,
cores 3 / 3,4:

| build | T | wall min/median/max s | speedup vs T=1 | golden |
|---|---:|---|---:|---|
| clang P7 T=1 | 1 | 3.903/3.904/3.907 | 1.000x | PASS |
| **T=2 best skew (794+1)** | 2 | **4.976/5.002/5.021** | **0.780x** | **PASS** |
| T=2 K=64 atomic poll | 2 | 10.858/10.871/10.944 | 0.359x | PASS |
| T=2 K=64 bitmap | 2 | 11.617/11.640/11.681 | 0.335x | PASS |
| Verilator T=2 / T=4 | 2/4 | 9.68 / 7.01 | 0.403x / 0.557x | PASS |
| GSIM | 1 | 2.870 | 1.359x | PASS |

All final-A/B runs: 1,510,403 cycles, good trap, PC `0x80003aa6`, code 0,
513-byte UART sha `0a299bbf...`; the 200k prefix is also golden.  Variability
0.10% (T=1) and 0.90% (T=2).  M2's own skew median was 5.024 s; M3 measured
5.002 s, within 0.5%.

Decomposition (M2 stats/STATUS): the skew map has only **26 cross fields / 51
pairs**, yet is still 0.78x; the fixed 2-thread synchronization cost dominates.
K=64 has 2,810 fields / 17,851 pairs, 14.7 exchange + 22.0 fetch_or per cycle,
2.04 passes/cycle, and a **477 ns/call barrier at 3.17 calls/cycle** (~1.5 s
over the full image, 40% of the prefix).  The bitmap removes the RMWs
(13.0 pending stores + 13.0 loads/cycle) but is slower (11.64 s); plain cross
fields save only 9.6% (9.825 s).  The design is
**communication/synchronization-bound** at this EIR group granularity.

Artifacts: `bench/results/mt/final/report.md`, `results.json`,
`ab-t2-skew/` (raw 3-round runs), `m2_t2_skew.build.meta`,
`m2_t2_skew.stats.json`.

## P7 defaults and clang (final product side)

- `--lazy-pre` and `--commit-changed` are now the codegen defaults;
  `--no-lazy-pre` / `--no-commit-changed` restore the pre-P7 model
  byte-for-byte. Default g192 source sha `da14bec0...`; 13/13 fixtures pass
  with no flags.
- GCC+P7: 5.0417 -> 4.1616 s, **1.2122x** (5 rounds); second image 1.2190x.
- clang 23 `-O3` on the P7 default model: **3.8873 s**, **1.0565x** over
  GCC+P7 (5 rounds, 1.0511-1.0659), `.text` 1,071,733 B (-27.5%),
  binary 1,086,992 B. Second image: **4.4002 s**, **1.0674x**.
- vs references: 3.28x Verilator (12.76 s), 0.738x GSIM (2.87 s).
- The `< 3.5 s` (3.6x) bar is not met; the compiler gain on P7 is 5.65%
  (independent P6 cross-check 1.0625x / 3.9015 s), not the 9.49% measured on
  the pre-P7 model, because P7 removed the branch-heavy commit loop where GCC
  lost most. Stable on both images. P6's GCC PGO on the same model is
  2.976 s / 4.29x but workload-trained.

## P7 fusion recalibration (post-P7, clang)

Rebuilt the EIR from the frozen Stage 1 IR and re-swept the builder:
`max-expr-ops` 32/64/128/256 and cost budget 4/6/8 x fanout 4/8 (9 points,
200k prefix, clang + P7 defaults, cap 35/192). No candidate reaches +1%
(best budget4/fanout4 +0.11%), so no full-NPC run and no parameter change:
**fusion policy unchanged after P7** (64 / 6 / 8). Budget 4 cuts A 14.5% and
`.text` 2.9% but wall is flat; max-expr 32 loses 3.3%, 128/256 lose
1.9%/0.3%; fanout 4 alone loses 2.2%. Script `bench/p7_fuse_gen.py`, data
`out/p7/fuse/`, screens `bench/results/p7/fuse-pfx-*`.

## P7 chunk-local field caching (last single-thread lever)

Measurement-only `--field-cache word|chunk --field-cache-max N
[--field-cache-subset all|live]`, default off (default source still
`da14bec0...`). Census of class-0 fields per scope: chunk 212/443/600
(min/median/max), word 22/135/318, group 0/22/143; no chunk is <=192, so
chunk caching is structurally impossible. Prefix screen: chunk256 0.921,
chunk512 0.525, word24 0.998, word48 1.001, word96 0.930, word192 0.661,
word24-live 0.952, word48-live 0.889, word96-live 0.805. No candidate >=1%;
**single-thread frozen** at clang+P7 3.8873 s / 3.282x. Scripts
`bench/p7_fc_measure.py`, data `out/p7/fc/`, screens
`bench/results/p7/fc-pfx-*`.

G1 coverage: T=1 and T=2 PASS; **T=4 and T=8 were not built (stop rule), so
G1 T=4/T=8 are NOT covered**; GCC PGO + MT and T=4/T=8 MT were not produced.

## T=1 reference (final Gate baseline)

`bench/mt/build_t1.sh` runs codegen with
`--groups out/eir/npc.groups.g192.json --cap 192 --activation maskor
--dirty-regs --lazy-pre --commit-changed` (P7), then `-O3 -std=c++17` with
`bench/npc_main.cpp`.  The compiler is selected with `CXX`: `clang++` is the
default and writes `out/mt/npc_t1` / `bench/results/mt/t1.build.meta`; `g++`
writes `out/mt/npc_t1_gcc` / `t1_gcc.build.meta`.  `T1_SKIP_CODEGEN=1` reuses
the model, and the script fails unless `model.cpp` is still sha
`da14bec0...`.

| item | value |
|---|---|
| EIR | `out/eir/npc.eir.json` sha `6da3283d...` |
| groups | `out/eir/npc.groups.g192.json` sha `2b112c92...` |
| groups / fields / C / active words | 795 / 5,201 / 40,014 / 100 |
| `model.cpp` (P7) | sha `da14bec0626b...` (8,978,182 B), byte-identical to P7 `def` |
| `model.h` (P7) | sha `79ff965a...`, byte-identical to P7 `def` |
| clang 23.1.5 `-O3` (Gate) | `out/mt/npc_t1` sha `b5bf25fd...`, `.text` 1,017,687 B |
| GCC 16.2.1 `-O3` (cross-check) | `out/mt/npc_t1_gcc` sha `265515d6...`, `.text` 1,421,000 B |
| published clang T=1 | **3.9015 s** (P6 cross-validation, Gate) |
| published GCC T=1 | 4.1788 s (P6 cross-validation) |
| published GCC PGO T=1 | **2.9758 s** (P6, workload-specific: 200k same-image training) |
| GSIM / Verilator T=4 references | 2.870 s / 7.01 s |

The clang binary's `.text` (1,017,687 B) and RSS (136,084 KiB) match the P6
cross-validation exactly; the GCC `.text` (1,421,000 B) also matches.  PGO is
a release alternative only: its profile is trained on the first 200,000 cycles
of the same image, so every PGO number must be labelled workload-specific and
is never the plain Gate baseline.

Golden is unchanged.  g192 + maskor + P7 produces byte-identical UART: 200k
prefix 80 B sha `1d40202d...`; full 513 B sha `0a299bbf...`, checksum
`201d82f4a3363350`, 1,510,403 cycles, PC `0x80003aa6`, code 0, good trap.

## Self-check: clang + P7 T=1 (2026-12-06, cores 3)

Every timing window was wrapped **outside** in
`flock /home/abc/gsim-probe/build.lock` (no other build can start), and each
run inside that is wrapped in `flock bench.lock -c 'taskset -c 3 ...'`.  This
is the build-lock-then-bench-lock order the other MT workers also use.  Wall
is measured from a timestamp written after the bench lock is acquired.

| check | point | wall s (min/median/max) | user s | RSS KiB | golden |
|---|---|---|---:|---:|---|
| `check_mt.py` 200k prefix | clang T=1 | 0.563 | 0.503 | 136,020 | PASS |
| `check_mt.py` full | clang T=1 | 3.902 | 3.840 | 135,848 | PASS |
| `ab_mt.py`, 3 rounds, prefix | clang T=1 | 0.562/0.562/0.571 (1.70%) | 0.503 | 135,928 | PASS |
| `ab_mt.py`, 3 rounds, full | clang T=1 | 3.909/**3.910**/3.928 (0.49%) | 3.854 | 135,956 | PASS |
| `ab_mt.py`, 3 rounds, full | gcc T=1 (cross) | 4.114/**4.151**/4.155 (1.01%) | 4.085 | 136,352 | PASS |
| `ab_mt.py`, 3 rounds, full | Verilator T=1 | 12.660/**12.701**/12.701 (0.32%) | 12.627 | 139,200 | PASS |

- clang + P7 T=1 is **3.902-3.910 s** wall, **user 3.840-3.854 s**: +0.02% to
  +0.22% against the published 3.9015 s, and inside the expected 3.83-3.90 s
  user range.  This is the new Gate baseline.
- gcc cross-check is 4.151 s (published 4.1788 s); clang/gcc ratio 1.062x.
- Verilator T=1 is 12.701 s; clang is 3.25x faster.
- `wall/user` 1.016 (clang), 1.013 (gcc), 1.004 (Verilator), all under 1.15.
- P7 flags were verified from the build meta for every prototype point
  (`--lazy-pre`, `--commit-changed`); without them `ab_mt.py` refuses (exit 3).
- The earlier GCC-only self-check (5.026 s) and clang non-P7 self-check
  (4.598/4.633 s) remain in `bench/results/mt/` as history.

## Final objective and A/B readiness (bitmap phase)

The objective changed after the interim stop: **G2 was withdrawn**.  M2 used a
bitmap design plus a T=2 owner-map Pareto to pick the best point; the
prototype would ship only at **>= 1.15x** against clang+P7 T=1.  M2's best is
the **T=2 794+1 skew map**; M3 ran the final 3-round A/B against T=1
(5.002 s, **0.780x**) and the result is negative.  See "Final result" above.

The harness already accepts the bitmap artifacts:

- point identity: `--proto [TAG:]T=PATH`, `--compiler TAG=CXX`,
  `--pgo TAG`, `--p7-flags [TAG:]T=FLAGS`;
- M2 metadata: `--proto-meta [TAG:]T=PATH` accepts a key=value `.build.meta`
  or a JSON manifest (sha, cxx, flags/generator, pgo, train_cycles, model,
  text_bytes); `--proto-stats [TAG:]T=PATH` accepts `stats.json` or a model
  directory and fills the decomposition table;
- decomposition aliases: cross fields/pairs/classes, inbox words/pad,
  `exchange`/`fetch_or`/RMW/`pending_line`, `barrier_ns`, pass count and
  histogram, looked up under `mt.*`, `mt.counters.*`, `counters.*`,
  `runtime.*`, `profile.*`; missing fields print `-`;
- `--best-t N` puts only the selected T in the main table; other T>1 points
  go to the appendix;
- the release check compares GCC PGO + MT against clang + MT at the same T:
  `>= 1.05x` marks it a release alternative, otherwise the report says
  "not >=5%"; PGO is always labelled workload-specific;
- a prototype point whose meta/declaration lacks
  `--lazy-pre --commit-changed` is refused (exit 3) before any timing.

Final table columns are fixed: T=1 clang plain (3.9015) and GCC PGO (2.9758),
the measured best T (clang/gcc/PGO as available), Verilator at the same T
(measured, else 12.76 / 9.68 / 7.01), and GSIM 2.870; every row carries wall
min/median/max, speedup vs T=1, speedup vs Verilator at the same T, RSS,
`.text`, and golden status.

Run protocol used: one interleaved 3-round A/B for the best T only, outer
`build.lock` + inner `bench.lock`, cores 3 for T=1 and 3,4 for T=2, then
commit/push the results and this report.  T=4 was never built, so it is not
an appendix timing row.  T=8 remains G1-only: one prefix and one full on
`3,4,5,8,9,10,11,12` (never fewer than eight cores); M2 did not provide T=8,
so G1 T=8 is uncovered.

### Previous milestone (superseded by the bitmap phase)

M2 published P7-based T=1 and T=2 builds under
`/home/abc/gsim-sv-proto-m2/out/mt/` and then hit the earlier stop rule: its
T=2 poll build was 0.36x against T=1 clang.  That result is now superseded by
the bitmap work; the golden checks below remain valid for the binaries they
name, and no T=4/T=8/PGO binary existed at that point.  M3 independently ran the G1 golden check on every
published binary (`bench/mt/check_mt.py`, bench.lock, the per-T core set):

| build | binary | T | prefix | full | wall s (single run) | user s | RSS KiB |
|---|---|---:|---|---|---:|---:|---:|
| M2 T=1 clang | `1035a951` | 1 | PASS | PASS | 4.070 | 4.015 | 136,080 |
| M2 T=1 gcc | `f5bc6b93` | 1 | PASS | PASS | 4.205 | 4.145 | 136,348 |
| M2 T=2 clang (poll) | `fd1f8f0b` | 2 | PASS | PASS | 10.744 | 21.230 | 136,332 |
| M2 T=2 gcc (poll) | `fea94baa` | 2 | PASS | PASS | 11.357 | 22.354 | 136,852 |

All four: 1,510,403 cycles, PC `0x80003aa6`, code 0, good trap, full UART
sha `0a299bbf...`, prefix sha `1d40202d...`.  The T=2 single-run walls match
M2's own 3-round medians (clang 10.871 s, gcc not timed) within noise.

Notes and gaps:

- M2's `out/mt/build_mt.json` records only the T=1 binaries/shas and no
  codegen flags; the T=2 model is `out/mt/model_t2` sha `51016a39...`
  (`absorb=poll`, `inputs_dirty_` present), which differs from the sha quoted
  in M2's status (`ac101641...`).  The binaries checked above are the ones in
  `out/mt`; the stale status sha should be corrected by M2.
- Because no T=2 `*.build.meta` declares `--lazy-pre --commit-changed`,
  `ab_mt.py` **refuses** to emit a T=2 A/B table (verified: exit 3,
  "prototype build declares no --lazy-pre/--commit-changed").  A formal T=2
  A/B needs either M2 metadata or an explicit
  `--p7-flags clang:2='--lazy-pre --commit-changed'` declaration, and the lead
  window.  Until then M2's own T=2 timing is the only number.
- The M2 T=1 builds pass golden but are 4.07 s (clang) / 4.21 s (gcc) in a
  single run versus 3.91 s / 4.15 s for the frozen T=1; a 3-round interleaved
  A/B would be needed to call that a codegen regression.  They are not Gate
  points; the frozen clang T=1 is the Gate baseline.

### G1 coverage

| T | prefix | full | status |
|---:|---|---|---|
| 1 | PASS | PASS | covered (frozen T=1 and both M2 T=1 builds) |
| 2 | PASS | PASS | covered (M2 clang and gcc) |
| 4 | not run | not run | **NOT COVERED: not built (stop rule)** |
| 8 | not run | not run | **NOT COVERED: not built (stop rule)** |

G1 is **not** satisfied at T=4 and T=8; this is a coverage gap, not a pass.

## Final Gate table (negative result)

Gate is **not met**: the best MT point is T=2 skew at **0.780x** of clang P7
T=1 (5.002 s vs 3.9015 s), below both the 1.15x publish threshold and the
withdrawn 1.8x G2 target.  The full table, per-run golden evidence and
decomposition are in `bench/results/mt/final/report.md`.

| build | compiler | T | wall s | speedup vs T=1 | speedup vs Verilator same T | speedup vs GSIM |
|---|---|---:|---:|---:|---:|---:|
| frozen T=1 (Gate) | clang 23 `-O3` | 1 | **3.9015** | 1.000x | 3.270x (V1 12.76) | 0.736x |
| frozen T=1 (measured) | clang 23 `-O3` | 1 | 3.904 | 1.000x | 3.268x | 0.734x |
| frozen T=1 reference | GCC 16 PGO | 1 | 2.9758 | 1.311x | 4.288x | 0.964x |
| **T=2 best skew** | **clang 23 `-O3`** | 2 | **5.002** | **0.780x** | 1.935x (V2 9.68) | 0.574x |
| T=2 K=64 atomic | clang 23 `-O3` | 2 | 10.871 | 0.359x | 0.890x | 0.264x |
| T=2 K=64 bitmap | clang 23 `-O3` | 2 | 11.640 | 0.335x | 0.832x | 0.247x |
| Verilator | Verilator | 2 | 9.68 | 0.403x | 1.000x | 0.297x |
| Verilator | Verilator | 4 | 7.01 | 0.557x | 1.000x | 0.409x |
| GSIM | GSIM | 1 | 2.870 | 1.359x | 2.443x | 1.000x |
| MT T=4 / T=8 / PGO+MT | — | — | not built | — | — | — |

## Design status at the time of this self-check

M1's current numbers are `MT-DESIGN.md` section 0 (g192, maskor).  Two results
matter to M3's plan:

- T=4 barrier on dedicated cores 3,4,5,8 is **215.2 ns** (measured, not
  extrapolated); Verilator T=4 stays 7.01 s.
- M1's cross-slice edge microbench (`bench/mt/cross_edge_bench.cpp`) measured
  6.4-14.7 ns per cross-slice edge, which adds 1.7-3.9 s over the full image
  and invalidates the earlier 1.70x/1.98x block-cyclic prediction (corrected
  T=4: 1.08x serial / 1.18x with a 4-way commit in the best case, slower than
  T=1 in the four-thread steady state).  M2's direction after this correction
  belongs to the lead; M3's correctness and A/B interface below is unchanged.

## Interfaces for M2

Binary/model naming the harness expects:

| T | binary | model dir | cores |
|---:|---|---|---|
| 1 | `out/mt/npc_t1` (clang Gate), `out/mt/npc_t1_gcc` (cross-check), M2 same-generator T=1 builds | `out/mt/model_t1` | `3` |
| 2 | `out/mt/npc_t2` | `out/mt/model_t2` | `3,4` |
| 4 | `out/mt/npc_t4` | `out/mt/model_t4` | `3,4,5,8` |
| 8 | `out/mt/npc_t8` | `out/mt/model_t8` | `3,4,5,8,9,10,11,12` |

M2 may keep its artifacts in `/home/abc/gsim-sv-proto-m2/out/mt/`; M3 will
pass the real paths with `--proto TAG:T=PATH --proto-model TAG:T=DIR`, so the
names above are a convention, not a hard requirement.  Tags separate the
compilers, e.g. `--proto clang:4=/path/npc_t4_clang --proto gcc:4=/path/npc_t4_gcc`;
the compiler is read from the matching `*.build.meta` (or `--compiler TAG=CXX`)
and printed in the report.  The prototype CLI must stay
`<binary> <image> [max-cycles] --uart-out FILE` (the `npc_main.cpp` harness).
If threads are selected by environment instead of one binary per T, M2 must
state the variable: the harness supports `--proto-env T=K=V` and `--env K=V`
(e.g. `--proto-env 2=GSIM_THREADS=2`).

The A/B invokes, per point, exactly:

```sh
flock /home/abc/gsim-probe/bench.lock -c \
  'taskset -c <cores> <binary> <image> --uart-out <uart>'
```

Core sets are fixed per T (above) and can be overridden with
`--cores T=LIST`.  A point is marked **blocked** (no number reported) if a
target core is not idle within `--idle-timeout` (600 s).

What M3 needs in M2's `STATUS.md` before the first T=2 run:

1. Paths, source/binary shas, build flags, generator arguments for every T
   (threads, partition/owner map, block-cyclic K, dirty-reg changes), for
   **clang, gcc and GCC PGO** (same model source, `.text` and binary sha
   differ).  Also state the **best T** chosen by the bitmap scan and whether
   T=4 beat T=2.
   M1 publishes the owner arrays in `bench/mt/partitions.json` and
   `bench/results/mt/owner_map_t{2,4,8}_k64.json`; M2 must pass the owner
   array, not a K number (M2's run length vs M1's run count differ).
2. Measured settle pass distribution per phase (1 / 2 / 3+ passes) on the
   200k prefix and, if available, the full image.
3. Barrier cost measured per T on the dedicated core set (not extrapolated),
   including the T=4 number on `3,4,5,8`.
4. TSan result on the 200k prefix, with compiler and flags.
5. `stats.json` partition/runtime keys: `threads`, slice/owner map, cross
   fields/pairs/classes, inbox words/pad, exchange/fetch_or/pending-line
   counters, barrier ns, pass count/histogram.  M3 accepts them under
   `mt.*`, `counters.*`, `runtime.*` or `profile.*`; absent fields are shown
   as `-`, but cross fields and pass counts are required for the
   decomposition table.
6. Thread selection mechanism and pinning environment (`GSIM_THREADS`,
   `GSIM_MT_PIN`, or one binary per T), plus any deviation from the M1 design.
7. A same-generator T=1 build so codegen regressions are separable from MT.

## Freeze state and reproduction

- M2 is frozen at `m2-mt` `225e1f9` (bitmap diagnostics + stop verdict); the
  final skew binary is `npc_t2_skew_clang` sha `2eb2d35b...`, model
  `model_t2_skew` sha `cadc3053...`, stats `5fb07fd0...`.
- M3 final artifacts are under `bench/results/mt/final/`; the A/B raw runs are
  in `final/ab-t2-skew/`.  Reproduce with the command in
  `final/report.md` (`ab_mt.py --rounds 3 --best-t 2 --no-verilator` under
  outer `build.lock`).
- No more points are run: T=4/T=8/PGO MT do not exist and are reported as not
  built, not as passes.

## Known limits / follow-ups

- The Verilator NPC has no cycle limit, so the 200k prefix A/B is
  prototype-only; Verilator correctness is checked on the full image.
- Signal-level mismatch localisation needs M2's per-cycle signal dump; the
  current bisection stops at the first divergent cycle and UART byte.  The
  hook is `check_mt.py` `phase_result`/`bisect`.
- Verilator model-source bytes are read from M1's `obj_dir` (read-only path,
  `--verilator-objdir-root`); prototype model bytes are from `out/mt/model_t1`.
- Variance retries re-measure the offending points as a new interleaved batch;
  a point that stays above 3% is reported with `variance above threshold` and
  does not silently enter the gate numbers.

## Implementation record (M2, `m2-mt` frozen at `3664a94`)

The MT codegen implementation, owner maps, diagnostics and exact rebuild
commands are in `m2-mt:STATUS.md` and `bench/mt/build_mt.py`. T=1 source
identity: `model.cpp` `da14bec0...` with
`--dirty-regs --activation=maskor --lazy-pre --commit-changed --threads 1`.

## P9 status: per-group functions vs g192 fused inline

Branch `p9`, worktree `/home/abc/gsim-sv-proto-p9`, base master `e06d445`
(P7 defaults + maskor + g192).

- P9-A done: `--group-func {off,inline,noinline,plain}` in
  `gen/eir/codegen.py`; default off is byte-identical to the P7 g192 model.
  g192 noinline prefix/full UART bit-identical (`1d40202d...` /
  `0a299bbf...`). g192 noinline: prefix 0.9972x, full 0.993-0.996x,
  `.text` +5.4%, compile CPU -16%.
- P9-B done: g48/g64/g96/g128/g192 under per-group functions.
  200k prefix vs g192 inline: 0.688 / 0.864 / 0.925 / 0.970 / 0.990.
  Same-grouping inline codegen: g48 0.791, g64 0.904, g96 0.929.
  No point >= 1%; no full-NPC winner.
- Full NPC checks: g64 inline 0.900x, g96 inline 0.932x, g192 noinline
  0.996x; all UART bit-identical.
- Verdict: H2 (inline/code bloat) rejected; H1 (small-group fixed overhead)
  confirmed. Current fused+inline g192 is optimal on this IR. Stop
  "smaller groups + per-group function" direction.
- Details: `P9-PROGRAM.md`, `P9-REPORT.md`; no upstream/PR.
