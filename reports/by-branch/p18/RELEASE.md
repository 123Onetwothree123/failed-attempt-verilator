# RELEASE: GSIM-style NPC model (single-thread default, MT opt-in)

Status: frozen single-thread default; MT opt-in. Base: master `2fa3411`
(single-thread freeze) plus the P8 build-configuration work and the MT
codegen now merged on master. Product source is unchanged
(`model.cpp` sha `da14bec0...`). No upstream change and no PR. The default
binary, model source and performance claim are single-threaded;
`release/build.sh --threads N` is an extra, opt-in build.

Release build configurations:

- plain: `clang++ -O3 -flto -std=c++17` (portable, no profile).
- PGO: `clang++ -O3 -march=x86-64-v3 -std=c++17` + 200k clang profile
  (host-specific ISA, workload-specific profile).
- backup: GCC PGO (`g++ -O3 -std=c++17` + 200k GCC profile), no `-march`.
  GCC loses 1.8-2.0% with every usable `-march`, so the backup stays generic.

## Default source verification

`release/build.sh` regenerates the model from
`out/eir/npc.eir.json` + `out/eir/npc.groups.g192.json` with
`--dirty-regs --activation=maskor --lazy-pre --commit-changed`. On the frozen
tree this produces:

```
model.cpp 8,978,182 B
sha256 da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398
```

This matches the P7/P8 default-source hash. P8 changed build flags only; the
LTO plain binary sha is `a185cec5...`, identical to the P8 artifact.

## Final gate

Three images, two release configs, 5 interleaved rounds each on isolated core
7 under `bench.lock`; every run required `wall/user < 1.15`. Median
(min/max) wall seconds; all cells passed UART, halt PC/code and cycle
correctness.

| image | build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---|---:|---|---:|---:|---:|
| microbench | plain LTO | 3.8888 | 3.8601/3.8939 | 3.288x | 2.577x | 0.742x |
| microbench | clang PGO+v3 | 2.9266 | 2.9179/2.9347 | 4.369x | 3.424x | 0.986x |
| variant 4x | plain LTO | 4.4294 | 4.3084/4.4487 | 3.226x | 2.526x | 0.721x |
| variant 4x | clang PGO+v3 | 3.3462 | 3.2944/3.3720 | 4.270x | 3.344x | 0.955x |
| CoreMark 5 | plain LTO | 14.6358 | 14.4842/14.7477 | 3.350x | 2.629x | 0.738x |
| CoreMark 5 | clang PGO+v3 | 10.9538 | 10.9089/11.0073 | 4.476x | 3.513x | 0.986x |

References (medians): Verilator GCC 12.7857 / 14.2873 / 49.0245 s;
Verilator clang 10.0221 / 11.1907 / 38.4791 s; GSIM 2.8844 / 3.1952 /
10.8036 s. The Verilator clang column is the fair compiler baseline: the
generated C++ model rebuilt with `clang++ -O3`; see the caveat below.

PGO gain against the same-image plain LTO build:

| image | PGO vs plain LTO |
|---|---:|
| microbench | 24.74% |
| variant 4x | 24.45% |
| CoreMark 5 | 25.16% |

P8 measured the same configurations at 3.7841 s and 2.8703 s on a faster host
state (5 rounds, core 13); the LTO plain binary is byte-identical
(`a185cec5...`). On the final-gate host the references and both configs are
1-2% slower. Absolute walls are not comparable across sessions: in this
session the frozen non-LTO clang binary measured 3.9589 s and Verilator GCC
12.7857 s, versus 3.8809 / 12.5687 s in the prior gate. Direct same-host A/B
confirms the levers:

| comparison | baseline s | candidate s | speedup |
|---|---:|---:|---:|
| plain LTO vs frozen clang `-O3` | 3.9589 | 3.8912 | 1.0173x (+1.71%) |
| clang PGO+v3 vs GCC PGO | 3.0450 | 2.9352 | 1.0374x (+3.61%) |

No image x config regressed by more than 3% on either comparison, and no cell
failed golden.

Build metrics:

| build | compiler | flags | `.text` B | binary B | compile CPU s | RSS KiB |
|---|---|---|---:|---:|---:|---:|
| plain LTO | clang++ 23.1.5 | `-O3 -flto -std=c++17` | 1,004,785 | 1,071,792 | ~18 | 136,076 |
| clang PGO A | clang++ 23.1.5 | `-O3 -march=x86-64-v3` + 200k A profile | 1,433,305 | 1,521,936 | ~46 | 136,320 |
| clang PGO B | clang++ 23.1.5 | same, 200k B profile | 1,257,913 | 1,345,808 | ~46 | 136,340 |
| clang PGO C | clang++ 23.1.5 | same, 200k C profile | 1,293,657 | 1,378,576 | ~46 | 136,372 |
| GCC PGO backup | g++ 16.2.1 | `-O3 -std=c++17` + 200k profile | 1,451,865 | 1,536,784 | ~147 | 136,456 |
| Verilator GCC | prebuilt | NPC build, `-O3` | 1,853,308 | 2,458,248 | -- | 139,256-139,336 |
| Verilator clang | clang++ 23.1.5 | model sources `-O3 -std=c++20` | 1,601,025 | 2,213,160 | 32.2 | 138,996-139,090 |
| GSIM | prebuilt | -- | -- | 878,064 | -- | 37,568 |

PGO is trained on the first 200,000 cycles of each image: A = microbench,
B = variant 4x, C = CoreMark 5. Clang PGO uses
`-fprofile-instr-generate` -> train -> `llvm-profdata merge` ->
`-fprofile-instr-use`. GCC PGO uses `-fprofile-generate` -> train ->
`-fprofile-use -fprofile-correction`.

Release binary sha256:

- plain LTO `a185cec5f6534633894870bf2ab52a6c9e90e47550b2e4b048e92a83352eb1ad`
- clang PGO A `a153d65afb783b0b6b2ca36cb96b950a0e9be17dc489aedc721c22821a75de1d`
- clang PGO B `cafefbd2814ebdb26964a05ed7412899c3713f036434c3b797fd1c36e06a9ec5`
- clang PGO C `25d87e49aafbee95d1ecc49d9f87342c0352010bc65f3ef7db6c2517137d84c9`

## Reproduce

```sh
# plain release: clang -O3 -flto (default)
./release/build.sh

# release PGO: clang PGO + x86-64-v3, trained on the target image
TRAIN_IMAGE=/path/to/image.bin \
  ./release/build.sh --pgo --clang --march=x86-64-v3

# portable PGO backup: clang PGO without -march (no v3)
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo

# no-v3 GCC PGO backup
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo --gcc

# correctness check
./release/run.sh out/release/npc /path/to/image.bin \
  --uart-out /tmp/uart.bin --golden bench/data/stage2_golden_uart.bin \
  --cycles 1510403
```

`--no-lto` disables LTO; `--lto` forces it on (PGO+LTO measured 4-6% slower
and is not a release config). `OUT`, `MODEL`, `EIR`, `GROUP_FILE`,
`BUILD_LOCK`, `TRAIN_IMAGE`, `TRAIN_CYCLES`, `TRAIN_CPU`, `TRAIN_CPUS` and
`LLVM_PROFDATA` are environment overrides. Both scripts were tested from a
clean `/tmp` working directory against the frozen tree.

Fair Verilator baseline:

```sh
SRC=/home/abc/ysyx-workbench/npc/build/.../obj_dir_ysyx_26030103_npc \
OUT=out/release/verilator-clang ./release/verilator_clang.sh
```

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
MT from `MT-REPORT.md`, T=1 from the single-thread release):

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

## Known limitations

- **`-march=x86-64-v3` is host-specific.** v3 is the AVX2 baseline, not
  portable to pre-v3 x86-64 hosts; `v4` SIGILLs on this CPU. The plain
  release has no `-march` and is portable. GCC `-march` variants are all
  negative on this host; the GCC PGO backup stays generic.
- **PGO is weak workload-specific.** The profile is trained on the first
  200k cycles of one image. A GCC PGO 3x3 cross-training matrix gives
  26.7-28.7% over GCC plain on every train/test pair (no cell below 5%, none
  regressed), so it is not checkpoint-specific on this core. It is still a
  profile of this NPC workload family; do not assume it transfers to another
  RTL design or microarchitecture. Clang PGO is +31.3% over clang plain on
  the primary image (the old P6 "+0.24%" note is not reproduced).
- **Verilator clang baseline is a partial rebuild.** `verilator_clang.sh`
  recompiles the Verilator-generated `V*` sources with `clang++ -O3` and
  relinks them against the existing GCC-compiled harness objects. It is a
  model-source compiler swap, not a full NPC toolchain rebuild. Rebuilding
  the same sources with GCC `-O3` gives `.text` 1,854,401 B vs the shipped
  1,853,308 B, so the shipped binary is treated as the GCC `-O3` reference.
- Scope: 2-state, single-clock, synthesizable subset; no timing, DPI,
  4-state, multi-clock, VPI or traces. Correctness covers three images plus
  the 13 EIR fixtures, not a randomized differential campaign.
- PGO+LTO is 4-6% slower than PGO alone in both compilers and is not shipped.
- MT on NPC is opt-in and slower than its own T=1; see `MT-REPORT.md`.

## Artifacts

- `RELEASE.md` (this file)
- `release/build.sh`, `release/run.sh`, `release/verilator_clang.sh`
- `release/benchmark.md`, `release/known-limitations.md`
- `P8-REPORT.md` (build-configuration measurements)
- `bench/results/p5/p8-gate3-{primary,variant,coremark5}/ab.json`
- `bench/results/p5/p8-delta-{plain,pgo}/ab.json`
- `P5-REPORT.md`, `P5-PROGRAM.md`
