# P6 report: compiler, code layout and state storage

Date: 2026-12-06. Branch `p6` at `/home/abc/gsim-sv-proto-p6`.
Base: `7970ffd` (Stage 4b: `maskor` default, g192 product groups); late
compiler cross-validation merged to `ed41747` (P7 lazy-pre + commit-changed).
All runs: whole-trial `flock /home/abc/gsim-probe/bench.lock`,
`taskset -c 9/10`, `wall/user < 1.15`, full-image UART golden
`0a299bbf...`, `HIT GOOD TRAP` at 1,510,403 cycles.

## Headline

The one effective lever is the compiler. **clang 23 `-O3` is 9.5% faster
than GCC 16 `-O3`** on the same model, with 28.6% smaller `.text` and 3.6x
lower compile CPU. GCC PGO adds another **12.7% over GCC plain** (and 3.6%
over clang) but needs workload-specific training. Every codegen, layout and
state-storage item in P6-B..F measured negative or below the 1% gate.

After the P7 merge the plain gap narrows to **+6.64%** (still >=5%, so clang
stays the release compiler), while GCC PGO becomes much stronger:
**2.976 s / 4.29x Verilator**, 23.5% faster than clang plain.

| build | wall median s | vs Verilator | vs GSIM | `.text` B | RSS KiB | compile CPU s |
|---|---:|---:|---:|---:|---:|---:|
| GCC 16 `-O3` (base) | 5.063 | 2.523x | 0.565x | 1,457,185 | 136,512 | 50.0 |
| **clang 23 `-O3`** | **4.583** | **2.787x** | **0.625x** | 1,040,743 | 136,108 | **13.9** |
| GCC PGO `-O3` | **4.460** | **2.885x** | **0.649x** | 1,431,113 | 136,500 | 146.2 |
| clang PGO `-O3` | 4.616 | 2.787x | 0.627x | 1,881,254 | 136,640 | 66.9 |

Plain clang vs GCC: 5-round interleaved A/B, median ratio **1.1000x**
(+9.49%); clean-round gains 8.2-10.2%. Second image
`bench/data/microbench_variant_test4x.bin`: **1.1039x (+9.44%)**, so the
compiler gap is workload-stable. GCC PGO vs clang: 5 rounds **1.0404x
(+3.60%)**; variant image 3 rounds **1.0365x (+3.65%)**.

## P7 cross-validation update (`ed41747`, late addition)

P7 changes the commit path (`--lazy-pre` + `--commit-changed`), so the P6
compiler result was re-checked on the P7 default model
(`out/p6/base-p7/model`, byte-identical to P7's `out/p7/g192/cc` model,
model.cpp sha `da14bec0...`). One 5-round isolated A/B per comparison, same
golden, core 10, no code changes.

| build | wall s | vs Verilator | vs GSIM | `.text` B | RSS KiB | compile CPU s |
|---|---:|---:|---:|---:|---:|---:|
| GCC 16 `-O3` (P7 base) | 4.1788 | 3.056x | 0.681x | 1,421,000 | 136,408 | 49.6 |
| **clang 23 `-O3`** | **3.9015** | **3.273x** | **0.730x** | 1,017,687 | 136,084 | 13.9 |
| **GCC PGO `-O3`** | **2.9758** | **4.292x** | **0.957x** | 1,451,865 | 136,520 | 147.9 |

- Plain clang is **+6.64%** over GCC (median ratio 1.0625; every round
  1.057-1.080). It is still above the 5% release threshold, so **clang
  remains the release plain compiler**.
- The advantage shrank from +9.49% (g192/maskor) to +6.64%: P7 moved the
  branchy 583-reg scan out of `commit()` into the producer, which was one of
  the shapes where clang beat GCC most. The remaining gap is still large
  enough to keep clang.
- GCC PGO is now **23.5% faster than clang plain** (1.3037x), far above the
  previous +3.6%. P7's producer candidate list is much more PGO-friendly
  than the old commit scan. PGO remains a backup, not the plain default; its
  profile is still workload-specific (trained on the first 200k cycles).
- `.text`: clang is 28.4% smaller than GCC plain; PGO is 2.2% larger than
  GCC plain. RSS is within 0.4 MB across builds.
- Verilator/GSIM ratios use the reference medians measured in the plain
  trial (12.771 / 2.848 s); the PGO A/B ran immediately after without refs.

## P6-A compiler comparison

Model and build are unchanged; only `CXX` and flags differ:
`g++ -O3 -std=c++17` vs `clang++ -O3 -std=c++17`, one translation unit plus
`bench/npc_main.cpp`.

PGO training uses the first 200,000 cycles of the same image, so both PGO
numbers are **workload-specific**:
GCC `-fprofile-generate` -> train -> `-fprofile-use -fprofile-correction`;
clang `-fprofile-instr-generate` -> train -> `llvm-profdata merge` ->
`-fprofile-instr-use`.

Clang PGO is **NO-GO**: +0.24% over clang plain, `.text` grows 80.7%, and
the profile run costs 66.9 s CPU. It is not kept.

Compiler-flag screens against clang plain (3 rounds each):

| flags | gain | `.text` B | verdict |
|---|---:|---:|---|
| `-march=native` | +1.00% (3r), +0.84% (5r) | 1,033,783 | below 1% in confirmation; host-specific, not kept |
| `-fno-pie -no-pie -fno-stack-protector -fno-plt` | +0.83% | 1,040,550 | below 1% |
| `-fno-stack-protector` | -0.30% | 1,041,031 | no |
| `-fno-pie -no-pie` | -0.39% | 1,040,069 | no |
| `-fno-exceptions -fno-rtti` | +0.01% | 1,040,135 | no |
| `-fno-exceptions -fno-rtti -fno-unwind-tables` | +0.09% | 1,040,135 | no |

No portable flag beyond `-O3` survives. The native 5-round confirmation
(`bench/results/p6/A3/native-5/ab.json`) gave +0.84%, so it is rejected as
below the 1% gate in addition to being host-specific.

## P6-B BOLT

`llvm-bolt`, `perf2bolt` and `perf` are not installed, and there is no
package/network path in this worktree. BOLT is recorded unavailable and
skipped; no replacement post-link layout tool was substituted.

## P6-C field-width compaction (NO-GO)

Census of the g192 field arrays (not registers):

| stored bits | entries | today B | packed B |
|---|---:|---:|---:|
| <= 8 | 4,795 | 38,360 | 4,795 |
| 9-16 | 38 | 304 | 76 |
| 17-32 | 80 | 640 | 320 |
| 33-64 | 250 | 2,000 | 2,000 |
| 65-128 | 35 | 560 | 560 |
| > 128 | 3 | 216 | 216 |
| total | 5,201 | 42,080 | 7,967 |

The field arrays total 42 KB, already L1-resident. Storing per-entry at
uint8/16/32/64 requires `((uint64_t)field)` promotion at every read because
the generated expressions use 64-bit shifts/concat; without the cast the
result is wrong. With the cast, clang `.text` grows 8.4% and wall regresses
**21.49%** (g320 screen: -3.60%). RSS changes by -48 KiB. NO-GO.

## P6-D huge pages and prefetch (NO-GO)

- `MADV_HUGEPAGE` on all model memory vectors after `assign()`: g192
  **-1.19%**, g320 **-0.97%**. RSS +0 to +128 KiB; no TLB benefit at this
  working-set/access pattern. NO-GO.
- Chunk-entry `__builtin_prefetch` of the next chunk's first field per
  active word: **-0.30%**. The field arrays fit in L1; the prefetch is pure
  instruction overhead. NO-GO.
- Field/activity/register state (the whole `GsimModel` object) explicitly
  placed in a 2 MB-aligned heap arena and `MADV_HUGEPAGE`'d is **+1.29%**
  against the same heap arena without THP, but the heap arena itself costs
  more than the stack: heap+THP is **-0.26%** against the normal stack
  model. Calling `madvise(MADV_HUGEPAGE)` on the stack object in the
  constructor is **-1.62%**. The 42 KB field state plus register state does
  not benefit enough to pay for moving it off the stack. NO-GO.

## P6-E code layout (NO-GO)

- `__attribute__((hot))` on `step` and all `settle_cN`: **-0.18%**,
  identical `.text` size, no branch-predictor or section-layout gain.
- Group order inside each active word, constrained-topological sort by
  measured per-group activation counts (full-image profile): hot-first
  **-0.95%**, cold-first **-0.90%**. The native topological order is best;
  reordering only disturbs instruction locality.
- No change to field/data layout; P5's data-layout work is separate.

## P6-F vectorization (no retained change)

GCC `-fopt-info-vec-optimized` reports 748 vectorized locations in the base
model, mostly 16-byte basic-block parts and 2-byte pieces of wide shifts.
Disabling clang loop+SLP vectorization costs only **0.46%**, so auto-
vectorization is worth <1% and there is no narrow-field batch with enough
volume to justify explicit SIMD or `#pragma omp simd`. NO-GO.

### Per-item metrics (g192 base unless labelled)

All candidates are clang `-O3` except the PGO row. `wall` is the median of
its 3-round A/B; `.text` and compile CPU are the candidate build.

| candidate | base s | cand s | gain | RSS KiB base->cand | `.text` B | compile CPU s |
|---|---:|---:|---:|---:|---:|---:|
| clang PGO | 4.627 | 4.616 | +0.24% | 136,108 -> 136,640 | 1,881,254 | 66.9 |
| field compaction | 4.607 | 5.596 | -21.49% | 136,108 -> 136,176 | 1,127,879 | 14.2 |
| huge pages | 4.569 | 4.624 | -1.19% | 136,108 -> 136,092 | 1,041,335 | 13.8 |
| prefetch | 4.653 | 4.667 | -0.30% | 136,100 -> 136,112 | 1,041,447 | 14.2 |
| hot sections | 4.584 | 4.592 | -0.18% | 136,104 -> 136,108 | 1,040,743 | 13.6 |
| group hot-first | 4.660 | 4.704 | -0.95% | 136,116 -> 136,112 | 1,039,895 | 14.1 |
| group cold-first | 4.674 | 4.717 | -0.90% | 136,108 -> 136,108 | 1,040,039 | 14.0 |
| heap state + THP vs heap | 4.627 | 4.567 | +1.29% | 136,380 -> 138,260 | 1,040,375 | 13.9 |
| heap state + THP vs stack | 4.554 | 4.567 | -0.26% | 136,108 -> 138,256 | 1,040,375 | 13.9 |
| stack state `madvise` | 4.575 | 4.649 | -1.62% | 136,108 -> 136,116 | 1,040,791 | 13.9 |
| no loop/SLP vectorize | 4.655 | 4.676 | -0.46% | 136,116 -> 136,112 | 1,040,061 | 12.4 |
| g320 field compaction | 5.282 | 5.472 | -3.60% | 136,396 -> 136,348 | 1,398,399 | 56.6 (GCC) |

The corresponding negative-codegen patch (all options default off) is
`bench/p6-negative-options.patch`.

## Correctness and artifacts

Every kept and rejected binary above passed the full-image UART golden and
cycle count; the 200k prefix sha is `1d40202d...` on all builds. Base model:
`out/p6/base/model` (model.cpp 8,971,538 B, 795 groups, 100 active words).
Raw A/B rounds are under `bench/results/p6/`; each directory's `ab.json`
holds wall, CPU, RSS, ratios and UART sha.

Reproduce the winners:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 192 \
    --out out/p6/base/model --dirty-regs

python3 bench/p6_build.py --model out/p6/base/model \
    --main bench/npc_main.cpp --cxx clang++ \
    --flags '-O3 -std=c++17' --out out/p6/base/clang-o3/npc

python3 bench/p6_build.py --model out/p6/base/model \
    --main bench/npc_main.cpp --cxx g++ --flags '-O3 -std=c++17' \
    --kind gcc-pgo --out out/p6/A2/gcc-pgo/npc

python3 bench/p6_ab.py --baseline out/p6/base/clang-o3/npc \
    --candidate out/p6/A2/gcc-pgo/npc --rounds 5 --cpu 10 \
    --verilator <verilator-bin> --gsim <gsim-bin> \
    --out bench/results/p6/A2/gcc-pgo-vs-clang-5
```

## Keep/revert ledger

| lever | measured | status |
|---|---:|---|
| clang `-O3` (plain) | +9.5% on P6; +6.64% on P7, variant stable | **KEEP** |
| GCC PGO (workload-specific) | +12.7% vs GCC on P6; +23.5% vs clang on P7 | **KEEP, separate** |
| clang `-march=native` | +1.0% (3r), +0.8% (5r) | reject, below gate and host-specific |
| clang PGO | +0.24% | revert |
| field-width compaction | -3.6% / -21.5% | revert |
| huge pages (mem vectors) | -1.0% / -1.2% | revert |
| state THP (heap) | +1.3% vs heap, -0.3% vs stack | revert |
| state THP (stack) | -1.6% | revert |
| field prefetch | -0.30% | revert |
| hot sections | -0.18% | revert |
| group heat order | -0.9% / -1.0% | revert |
| explicit SIMD / no-vector ablation | <=0.46% headroom | no change |
| BOLT | unavailable | skipped |

## Gate

- Per-item keep threshold >=1%: only the compiler/PGO lever passes.
- Plain cumulative gate >=3%: **PASS**, +9.49% on g192; **+6.64%** after
  the P7 merge (`ed41747`), still above the 5% release threshold.
- Best plain portable: clang 23 `-O3 -std=c++17`.
- Best PGO: GCC 16 `-O3` plus the 200k-cycle GCC profile; on P7 it is
  **2.976 s / 4.29x Verilator**, 23.5% faster than clang plain.
