# P5 report: release polish and multi-image validation

Date: 2026-12-06. Owner: P5 lead. Worktree `/home/abc/gsim-sv-proto-p5`,
branch `p5`. Merged base: `597f6ac` (P7 defaults + P6 compiler
cross-validation). Measurements were taken on model sha `da14bec0...`, which
is unchanged by the default flip. Release package: `release/`.

## 1. Result

The release defaults are clang plain and GCC PGO on the P7 model
(`maskor`, g192 groups, `--lazy-pre --commit-changed`). Both pass
correctness on three images. The fair Verilator comparison recompiles the
Verilator-generated C++ model with `clang++ -O3`: that reference is
**10.0065 s** on the primary image, not 12.67 s. The prototype's fair ratio
is therefore **2.565x** for clang plain and **3.342x** for GCC PGO, while the
ratio against the shipped prebuilt Verilator remains **3.248x / 4.231x**.
GSIM is still faster than clang plain and roughly tied with PGO.

All numbers below are wall medians on isolated core 7, `bench.lock`,
`wall/user < 1.15`, and are copied from `bench/results/p5/fair2-*/ab.json`.

## 2. Verilator fair baseline

The shipped Verilator NPC binary is prebuilt with GCC. To remove the compiler
asymmetry, `release/verilator_clang.sh` copies the Verilator-generated
`Vriscv32e_npc_SimTop*.cpp/h` sources from the NPC `obj_dir`, recompiles them
with `clang++ -O3 -std=c++20 -DVERILATOR=1 ...`, and relinks against the
existing GCC-compiled harness objects. It is a model-source compiler swap,
not a full NPC toolchain rebuild; the harness is a small part of the runtime,
but this caveat is recorded in `release/known-limitations.md`.

Primary image, 3 interleaved rounds:

| build | wall s | `.text` B | binary B |
|---|---:|---:|---:|
| Verilator GCC (shipped) | 12.6707 | 1,853,308 | 2,458,248 |
| Verilator clang `-O3` | 10.0065 | 1,601,025 | 2,213,160 |
| GSIM | 2.8450 | -- | 878,064 |
| release clang plain | 3.9006 | 1,017,687 | 1,086,992 |
| release GCC PGO | 2.9946 | 1,451,865 | 1,536,784 |

Rebuilding the same Verilator sources with GCC `-O3` through the helper gave
`.text` 1,854,401 B, within 0.06% of the shipped binary, so the shipped binary
is treated as the GCC `-O3` reference.

## 3. Multi-image validation

Every image was run with four references and both release builds in the same
interleaved trial. UART bytes, halt PC, halt code and cycles all match the
golden values; each release binary is checked against the image UART golden.

| image | cycles | build | wall s | vs V-GCC | vs V-clang | vs GSIM |
|---|---:|---|---:|---:|---:|---:|
| microbench | 1,510,403 | clang | 3.9006 | 3.248x | 2.565x | 0.729x |
| microbench | 1,510,403 | PGO | 2.9946 | 4.231x | 3.342x | 0.950x |
| variant 4x | 1,685,195 | clang | 4.4412 | 3.177x | 2.501x | 0.715x |
| variant 4x | 1,685,195 | PGO | 3.4289 | 4.115x | 3.240x | 0.926x |
| CoreMark 5 | 5,889,515 | clang | 14.8220 | 3.308x | 2.612x | 0.729x |
| CoreMark 5 | 5,889,515 | PGO | 11.0297 | 4.445x | 3.510x | 0.980x |

Reference walls for the variant: Verilator GCC 14.1112, Verilator clang
11.1092, GSIM 3.1765. For CoreMark: 49.0231, 38.7171, 10.8047.

Normalized per-cycle cost for clang plain is 2.58 ns/cycle on the primary,
2.64 ns/cycle on the variant (+2.4%) and 2.52 ns/cycle on CoreMark. The
variant's small increase is below the 3% regression threshold. No image
regressed by more than 3% against either release build.

CoreMark was built from the AbstractMachine benchmark with `ITERATIONS=5`
(`ARCH=riscv64gc-npc`). The image and its 457-byte UART golden are committed
as `bench/data/coremark5-riscv64gc-npc.bin` and
`bench/data/coremark5_golden_uart.bin`.

## 3b. PGO cross-training matrix

Each PGO binary was trained on the first 200,000 cycles of one image and then
run on all three, together with the clang plain and GCC plain binaries in the
same interleaved trial. A = primary microbench, B = variant 4x, C = CoreMark 5.
Wall medians in seconds; gain is against GCC plain on the same test image.

| train \ test | A plain GCC 4.1108 | B plain GCC 4.6580 | C plain GCC 15.3602 |
|---|---:|---:|---:|
| A (microbench) | 2.9812 (27.48%) | 3.3948 (27.12%) | 10.9640 (28.62%) |
| B (variant) | 2.9956 (27.13%) | 3.4126 (26.74%) | 10.9530 (28.69%) |
| C (CoreMark 5) | 3.0062 (26.87%) | 3.4067 (26.86%) | 11.0889 (27.81%) |

Against clang plain (A 3.8859, B 4.3741, C 14.6713 s) the same cells are
22.0-25.3% faster. Every cell passes correctness; no cell regresses, and the
minimum cross-image gain is 26.74% against GCC plain, far above the 5%
threshold. Same-image training (diagonal) is 26.74-27.81%, so the profile is
not checkpoint-specific on this core. It is still a profile of this NPC
workload family; the release labels PGO **weak workload-specific** and keeps
clang plain as the default.

Raw data: `bench/results/p5/pgo-matrix-{primary,variant,coremark5}/ab.json`.

## 4. Release package

`release/` contains:

- `build.sh`: generates the model and builds clang plain (default), GCC plain
  (`--gcc`) or GCC PGO (`--pgo`). PGO trains 200k cycles on the primary image,
  then recompiles with `-fprofile-use -fprofile-correction`. `BUILD_LOCK`
  makes compiles/training hold the shared build lock.
- `run.sh`: runs an image, checks `HIT GOOD TRAP`, cycles and an optional UART
  golden.
- `benchmark.md`: compiler-, flag- and image-labelled tables, build metrics
  and raw-data paths.
- `known-limitations.md`: scope, fairness caveats, PGO workload dependence,
  GSIM comparison and rejected levers.
- `verilator_clang.sh`: fair-baseline rebuild helper.

End-to-end checks passed for both default and `--pgo`: the scripts rebuilt
binaries with sha256 `b5bf25fd...` (clang) and `87ac0e24...` (PGO), matching
the measured binaries, and both reproduced the primary UART golden, good trap
and 1,510,403 cycles.

## 5. Layout work: measured, then dropped

P5-A began with field/register heat profiling and layout A/B on g192 before
P6/P7 landed. Group-clustered field order plus hot register order measured
+1.8% on 5 rounds (forward `+2.13%`, swapped `+1.54%`); hot fields alone,
alignment and clustered registers were below 1% or negative. These runs used
the older g192 base and did not survive the P6 conclusion: field-width
compaction, huge pages, prefetch and group reorder were all negative, and P6
showed the field arrays are already L1-resident. Per the updated priority,
the layout code and binaries were not carried into the release; raw rounds
remain under `bench/results/p5/layout*` as negative evidence.

## 6. Artifacts

- `release/build.sh`, `release/run.sh`, `release/benchmark.md`,
  `release/known-limitations.md`, `release/verilator_clang.sh`
- `bench/p5_fair_ab.py` (multi-reference, two-candidate fair A/B)
- `bench/p5_verilator_clang.sh` (copy: `release/verilator_clang.sh`)
- `bench/p5_heat.py` (field/reg heat profiler, negative-result record)
- `bench/results/p5/fair2-{primary,variant,coremark5}/ab.json`
- `bench/data/coremark5-riscv64gc-npc.bin`,
  `bench/data/coremark5_golden_uart.bin`
- P5-PROGRAM.md, this report.

## 7. Branch / merge

Branch `p5`, worktree `/home/abc/gsim-sv-proto-p5`, merged to `master`.
No PR, no upstream change, no force-push.
