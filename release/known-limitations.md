# Known limitations

## Scope

- The model targets the NPC harness and the three images below. It is a
  2-state, single-clock, synthesizable-subset backend: no timing, DPI, 4-state
  values, multi-clock, VPI or traces.
- Correctness is established by full-image UART bytes, halt PC, halt code and
  cycle count against the golden references, plus the 13 EIR fixture tests.
  There is no randomized differential campaign in this release.
- The released model is `maskor + lazy-pre + commit-changed` with g128 groups
  (P14b rescan; P14 shipped g192). Those are codegen settings from `597f6ac`,
  frozen at `2fa3411`; `release/build.sh` passes them explicitly so the
  package also works on trees where they are still opt-in. P8 changes build
  flags only, P14 changes the model source, P14b changes the group cap.

## Fair Verilator baseline

- `release/verilator_clang.sh` recompiles the existing Verilator-generated
  `V*` C++ sources with `clang++ -O3 -std=c++20` and relinks them against the
  harness object files from the existing GCC build. It is a model-source
  compiler swap, not a full NPC toolchain rebuild with clang. The harness is a
  small part of the runtime, but this is not a bit-for-bit "all clang" build.
- The prebuilt Verilator binary is the reference shipped with the NPC tree.
  Rebuilding the same Verilator sources with GCC `-O3` using the same helper
  produced nearly identical `.text` (1,854,401 B vs 1,853,308 B), so the
  prebuilt number is treated as the GCC `-O3` reference.
- Verilator was generated with `--no-timing --x-assign fast --x-initial fast
  --noassert`; the comparison is against that generated model, not against a
  different Verilator configuration.

## PGO and ISA targeting

- The release PGO configuration is clang 23 PGO (`-fprofile-instr-generate`
  -> train -> `llvm-profdata merge` -> `-fprofile-instr-use`) with
  `-march=x86-64-v3`. The profile is the first 200,000 cycles of one training
  image.
- The final gate trains each image on its own 200k prefix. PGO is 24.74 /
  24.45 / 25.16% faster than the plain LTO build on A / B / C, and 3.61%
  faster than GCC PGO in a direct same-host A/B. Clang PGO is +31.3% over
  clang plain on the primary image; the old P6 note of "+0.24%" was not
  reproduced.
- **`-march=x86-64-v3` is host-specific.** v3 is the AVX2 baseline, not
  portable to pre-v3 x86-64 hosts; `v4` SIGILLs on this CPU. The plain
  release (`clang -O3 -flto`) has no `-march`. GCC `-march=native/v3` all
  lost 1.8-2.0%, so the GCC PGO backup stays generic (no v3).
- **PGO is weak workload-specific.** A GCC PGO 3x3 cross-training matrix
  (train A/B/C, test A/B/C) gives 26.7-28.7% over GCC plain and 22.0-25.3%
  over clang plain on every tested image; no cell regressed or fell below
  5%. Same-image training is 26.7-27.8%, so it is not checkpoint-specific on
  this core. It is still a profile of this NPC workload family; do not treat
  it as a portable default for another RTL design or microarchitecture.
- PGO remains a profile build, not the default. Plain release is clang LTO:
  it needs no training, is portable, and is +1.71% over the frozen clang
  `-O3` build in a direct same-host A/B (P8: +2.56%).
- PGO+LTO is 4-6% slower than PGO alone in both compilers and is not shipped.
- PGO compile cost is about 46 s CPU for clang (two model compiles plus
  training) and about 147 s for GCC, versus about 18 s for clang plain LTO.

## Multi-threading (opt-in)

- MT is **opt-in** with `release/build.sh --threads N`; the default is `1`
  and the default release binary and performance claim are unchanged. T=1
  still writes `$OUT/model` / `$OUT/npc`, while T>1 writes
  `$OUT/model_t$N` / `$OUT/npc_t$N`.
- On NPC the best measured MT point is T=2 skew at **5.002 s**, which is
  **0.780x** of its own T=1 (3.904 s): the runtime barrier and cross-slice
  field traffic cost more than the available parallelism.
- The same T=2 binary is still faster than Verilator at the same or a higher
  thread count: **1.94x** against Verilator T=2 (9.68 s) and **1.40x** against
  Verilator T=4 (7.01 s). MT therefore changes the reference comparison, not
  the ranking against the single-thread GSIM-style release.
- T=4 and T=8 on NPC were **not covered**: the stop rule fired after T=2 fell
  below 1.15x. `release/build.sh --threads 4` defaults to the generic `auto`
  owner map; NPC T=4 is unverified and may be slower.
- Conclusion: MT performance is **design-dependent**. NPC's fine-grained
  dynamic activity and cross-core field sharing limit this EIR execution
  model, but the MT design itself is effective when the design exposes coarse
  independent parallelism. `SYNTH-MT.md` / `bench/mt/synth/` build 32
  independent clocked banks (no cross-bank edges, 40,960 ops/cycle): T=4 is
  **2.85x**, T=8 **3.07x**, with bit-identical output on every cycle; g192
  grouping gives 2.83x / 3.15x and a 1536-level variant gives 3.09x / 4.02x.
  The residual is the per-cycle barrier/commit floor. Details and correctness
  evidence are in `MT-REPORT.md`.

## Performance caveats

- All timings are on one pinned core (core 7) on an Intel Core Ultra 9 275HX
  under WSL2, with the CPU otherwise isolated by `bench.lock`. Absolute wall
  times drift by roughly 1-2% between trials; ratios are the stable number.
  P8 measured the same release binaries at 3.7841 / 2.8703 s on a faster host
  state; direct same-host A/B still confirms the LTO and PGO+v3 gains.
- GSIM is slightly faster than the plain LTO release on every tested image
  (prototype/GSIM 0.721-0.742x). Clang PGO+v3 is close to GSIM: 0.986x on
  the primary and CoreMark, 0.955x on the variant.
- Per-cycle wall on the variant is about 2.1% higher than on the primary
  (2.63 ns vs 2.58 ns per cycle for plain LTO), below the 3% reporting
  threshold. CoreMark is slightly lower at 2.49 ns per cycle.
- The multi-image set is still small: two microbench images and one CoreMark
  image. It exercises different activity mixes and a 3.9x longer run, not a
  broad benchmark suite.

## Negative results not shipped

- P5 data layout work (field/register hot reordering, group-cluster ordering,
  alignment, narrow-width field storage) was measured at or below the 1% gate,
  and field-width compaction regressed badly in P6. None of it is in this
  release.
- P6 compiler/layout screens: `-march=native` (+0.84% confirmation), BOLT
  (tools unavailable), huge pages (-1.19%), prefetch (-0.30%), hot sections
  (-0.18%), group heat reorder (-0.95%). All rejected. The P6 clang-PGO
  "+0.24%" note was wrong; P8 measured +31.3%.
- P7 negative levers: event worklist (maintenance bound), cluster skip
  (95% of clusters live), switch/computed-goto dispatch (-36%/-6%),
  settle chunk sizes other than 4 words, and group heat reorder. All rejected.
- P8 negative/folded levers: batched activation propagation (+1.1% alone but
  redundant under LTO and -1.7% under PGO+v3), always-active group fast path,
  and state-field compression. GCC `-march` variants and PGO+LTO are also
  negative or below the gate.

## Images

- Primary: `microbench-riscv64gc-npc.bin`, 1,510,403 cycles,
  sha256 `36410da9d61b5a913e50c83902e47eda4e43f7ee0101c29179c9b164e2eb9ea9`.
- Variant: `bench/data/microbench_variant_test4x.bin`, 1,685,195 cycles,
  sha256 `607ab683b66e238dc2250c36a709fd3678cdf0f984ad1082c679bd1f14b915df`.
- CoreMark: `bench/data/coremark5-riscv64gc-npc.bin`, 5,889,515 cycles,
  sha256 `b69ff1ab6764c29d34fc27ef6d87b925e773026038af7d27fc860af8ab1972e9`.
  Built from the AbstractMachine CoreMark tree with `ITERATIONS=5` and
  `ARCH=riscv64gc-npc`; the source edit is one line in
  `include/core_portme.h`.
