# RELEASE: GSIM-style NPC model (single-thread default, MT opt-in)

Status: frozen single-thread default; MT opt-in. Base: master `2fa3411`
(single-thread freeze) plus the MT codegen now merged on master. This release
contains the P7 default model and the P5 release package. No upstream change
and no PR. The default binary, model source and performance claim are still
single-threaded; `release/build.sh --threads N` is an extra, opt-in build.

## Default source verification

`release/build.sh` regenerates the model from
`out/eir/npc.eir.json` + `out/eir/npc.groups.g192.json` with
`--dirty-regs --activation=maskor --lazy-pre --commit-changed`. On
`2fa3411` this produces:

```
model.cpp 8,978,182 B
sha256 da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398
```

This matches the P7 default-source hash, so documentation and codegen have
not drifted. The clang binary built from it is `b5bf25fd...` and the PGO
binary is `87ac0e24...` (image A profile).

## Final gate

Three images, two release configs, 3 interleaved rounds each on isolated core
7 under `bench.lock`; every run required `wall/user < 1.15`. Median (min/max)
wall seconds; all cells passed UART, halt PC/code and cycle correctness.

| image | build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---|---:|---|---:|---:|---:|
| microbench | clang plain | 3.8809 | 3.8661/3.8905 | 3.239x | 2.558x | 0.728x |
| microbench | GCC PGO | 2.9688 | 2.9657/2.9763 | 4.234x | 3.344x | 0.952x |
| variant 4x | clang plain | 4.3740 | 4.3671/4.3772 | 3.188x | 2.513x | 0.719x |
| variant 4x | GCC PGO | 3.4051 | 3.3847/3.4069 | 4.095x | 3.229x | 0.923x |
| CoreMark 5 | clang plain | 14.6650 | 14.6438/14.6800 | 3.302x | 2.599x | 0.730x |
| CoreMark 5 | GCC PGO | 11.0642 | 11.0455/11.1608 | 4.376x | 3.444x | 0.967x |

References (medians): Verilator GCC 12.5687 / 13.9453 / 48.4187 s;
Verilator clang 9.9288 / 10.9937 / 38.1082 s; GSIM 2.8268 / 3.1443 /
10.7010 s. The Verilator clang column is the fair compiler baseline: the
generated C++ model rebuilt with `clang++ -O3`; see the caveat below.

PGO gain against plain builds:

| image | vs clang plain | vs GCC plain |
|---|---:|---:|
| microbench | 23.50% | 27.47% |
| variant 4x | 22.15% | 26.97% |
| CoreMark 5 | 24.55% | 27.86% |

No image x config combination regressed by more than 3%: clang plain is
0.5-1.5% faster than the previous P5 gate and PGO is within 0.9% (CoreMark
+0.3%). No cell failed golden.

Build metrics:

| build | compiler | flags | `.text` B | binary B | compile CPU s | RSS KiB |
|---|---|---|---:|---:|---:|---:|
| clang plain | clang++ 23.1.5 | `-O3 -std=c++17` | 1,017,687 | 1,086,992 | 13.95 | 136,064-136,084 |
| GCC PGO A/B/C | g++ 16.2.1 | `-O3 -std=c++17` + 200k profile | 1,451,865 / 1,452,649 / 1,459,481 | 1,536,784 / 1,536,784 / 1,540,968 | ~147 each | 136,396-136,508 |
| GCC plain | g++ 16.2.1 | `-O3 -std=c++17` | 1,421,000 | 1,496,888 | 48.8 | 136,352-136,416 |
| Verilator GCC | prebuilt | NPC build, `-O3` | 1,853,308 | 2,458,248 | -- | 139,256-139,336 |
| Verilator clang | clang++ 23.1.5 | model sources `-O3 -std=c++20` | 1,601,025 | 2,213,160 | 32.2 | 138,996-139,060 |
| GSIM | prebuilt | -- | -- | 878,064 | -- | 37,508-37,564 |

PGO is trained on the first 200,000 cycles of each image: A = microbench,
B = variant 4x, C = CoreMark 5.

## Reproduce

```sh
# clang plain (default release)
./release/build.sh

# GCC PGO, trained on the target image's first 200k cycles
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo

# correctness check
./release/run.sh out/release/npc /path/to/image.bin \
  --uart-out /tmp/uart.bin --golden bench/data/stage2_golden_uart.bin \
  --cycles 1510403
```

`release/build.sh --gcc` builds GCC plain. `OUT`, `MODEL`, `EIR`,
`GROUP_FILE`, `BUILD_LOCK`, `TRAIN_IMAGE`, `TRAIN_CYCLES`, `TRAIN_CPU` and
`TRAIN_CPUS` are environment overrides. Both build and run scripts were
tested from a clean `/tmp` working directory against the frozen tree.

## Multi-threading (opt-in)

```sh
# T=1 is still the default and is byte-identical to the frozen release
./release/build.sh --threads 1

# T=2 writes out/release/model_t2 and out/release/npc_t2
./release/build.sh --threads 2 --partition bench/mt/owner_map_t2_skew.json

# The caller supplies the core set; --pin sets GSIM_MT_PIN for the workers
GSIM_MT_PIN=3,4 ./release/run.sh out/release/npc_t2 /path/to/image.bin \
  --pin 3,4 --uart-out /tmp/uart.bin \
  --golden bench/data/stage2_golden_uart.bin --cycles 1510403

# PGO + MT trains with the T=N binary itself, then rebuilds the same path
TRAIN_CPUS=3,4 ./release/build.sh --pgo --threads 2
```

`--threads 1..8` is validated. `--threads 2` defaults to the NPC least-bad
skew owner map, not a speedup point; T=4/T=8 default to `auto` (T=4 is
unverified and may be slower). Missing owner-map files warn and fall back to
`auto`.

Same-thread comparison with Verilator on the primary image (3-round medians;
MT from `MT-REPORT.md`, T=1 from the release gate):

| T | GSIM wall s | Verilator same T s | ratio (Verilator / GSIM) |
|---|---:|---:|---:|
| 1 | 3.904 | 12.76 | 3.27x |
| 2 | 5.002 | 9.68 | 1.94x |
| 2 vs Verilator T=4 | 5.002 | 7.01 | 1.40x |

MT is slower than its own single-thread release (0.780x) but still clearly
faster than Verilator at the same thread count and at T=4. It ships opt-in and
is not part of the default performance claim.

The negative NPC number is design-dependent, not a failure of the execution
model. On a synthetic design with coarse independent parallelism (32 clocked
banks, no cross-bank edges, 40,960 ops/cycle), the same MT build reaches
**2.85x at T=4** and 3.07x at T=8 with bit-identical output; the g192 grouping
gives 2.83x / 3.15x, and a 1536-level variant gives 3.09x / 4.02x. The
residual is the per-cycle barrier/commit floor. See `SYNTH-MT.md` and
`bench/mt/synth/`.

Fair Verilator baseline:

```sh
SRC=/home/abc/ysyx-workbench/npc/build/.../obj_dir_ysyx_26030103_npc \
OUT=out/release/verilator-clang ./release/verilator_clang.sh
```

## Known limitations

- **Multi-threading is opt-in and slower than its own T=1 on NPC.** The best
  MT point was T=2 skew at 0.780x of the clang P7 T=1 wall; synchronization
  and cross-slice field traffic exceed the available parallelism. It is still
  1.94x Verilator T=2 and 1.40x Verilator T=4, so it is released behind
  `--threads N` without changing the default. On a parallel-friendly
  synthetic design the same MT build scales (2.85x at T=4, `SYNTH-MT.md`), so
  the negative NPC result is design-dependent. NPC T=4/T=8 are not covered.
  See `MT-REPORT.md`.
- **PGO is weak workload-specific.** A profile trained on one of the three
  images still gives 26.7-28.7% over GCC plain and 22.0-25.3% over clang
  plain on all three (no cell below 5%, none regressed). It is not
  checkpoint-specific on this core, but it is still a profile of this NPC
  workload family; do not assume it transfers to another RTL design or
  microarchitecture. Clang plain remains the default. See
  `release/known-limitations.md`.
- **Verilator clang baseline is a partial rebuild.** `verilator_clang.sh`
  recompiles the Verilator-generated `V*` sources with `clang++ -O3` and
  relinks them against the existing GCC-compiled harness objects. It is a
  model-source compiler swap, not a full NPC toolchain rebuild. Rebuilding
  the same sources with GCC `-O3` gives `.text` 1,854,401 B vs the shipped
  1,853,308 B, so the shipped binary is treated as the GCC `-O3` reference.
- Scope: 2-state, single-clock, synthesizable subset; no timing, DPI,
  4-state, multi-clock, VPI or traces. Correctness covers three images plus
  the 13 EIR fixtures, not a randomized differential campaign.
- Clang plain beats GCC plain on all three final-gate images (5.19%, 6.19%,
  4.38%), so clang remains the plain default; the coremark gap is below the
  5% release threshold used in P6, but clang is still faster.

## Artifacts

- `RELEASE.md` (this file)
- `release/build.sh`, `release/run.sh`, `release/verilator_clang.sh`
- `release/benchmark.md`, `release/known-limitations.md`
- `bench/results/p5/final2-{primary,variant,coremark5}/ab.json`
- `bench/results/p5/pgo-matrix-{primary,variant,coremark5}/ab.json`
- `P5-REPORT.md`, `P5-PROGRAM.md`
