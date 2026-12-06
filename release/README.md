# Release package: GSIM-style NPC model

This is the P5 release package for the offline GSIM-style backend. It builds
and runs the generated C++ model on the NPC images used by the project and
records a compiler- and reference-matched benchmark table. It is not an
upstream Verilator feature and does not change any upstream default.
Multi-threading is an opt-in extra (`--threads N`); the single-thread model
remains the default and the default performance claim.

Product configuration:

- g128 groups (`out/eir/npc.groups.g128.json`), 761 groups, cap-ops 128.
  P14b rescan chose this over g192: full-image -2.33% plain, -2.22% PGO.
- `--activation=maskor` with `settle-chunk 4`.
- P7 flags `--lazy-pre --commit-changed`; defaults since `597f6ac`, frozen at
  `2fa3411`; the build script passes them explicitly.
- Plain default: `clang++ -O3 -flto -std=c++17` (portable).
- Release PGO: `clang++ -O3 -march=x86-64-v3 -std=c++17` plus a 200k clang
  profile (host-specific ISA, workload-specific profile).
- Backup: GCC PGO (`g++ -O3 -std=c++17`, no `-march`), and generic clang PGO
  without `-march`.

## Reproduce

```sh
# Plain release binary: clang -O3 -flto (default)
./release/build.sh

# Release PGO: clang PGO + x86-64-v3, trained on the target image
TRAIN_IMAGE=/path/to/image.bin \
  ./release/build.sh --pgo --clang --march=x86-64-v3

# Portable clang PGO, no -march
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo

# GCC PGO no-v3 backup
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo --gcc

# Opt-in BOLT block layout on plain LTO (P11).  Needs llvm-bolt, perf and
# perf2bolt; runs as root or with passwordless sudo unless BOLT_DATA is set.
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --bolt

# Reuse an existing fdata (tied to the input binary/build-id)
BOLT_DATA=/path/to/npc.fdata ./release/build.sh --bolt

# Correctness/run check
./release/run.sh out/release/npc \
  /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
  --uart-out /tmp/npc.uart --golden bench/data/stage2_golden_uart.bin \
  --cycles 1510403
```

`--no-lto` disables LTO; `--lto` forces it on (PGO+LTO is 4-6% slower and not
a release config). `--gcc` selects GCC plain; `--pgo` keeps the selected
compiler and picks clang or GCC PGO accordingly. `MODEL`, `EIR`,
`GROUP_FILE`, `OUT`, `BUILD_LOCK`, `TRAIN_*` and `LLVM_PROFDATA` are
environment overrides.

`--bolt` (P11, opt-in) relinks with `-Wl,--emit-relocs`, profiles
`TRAIN_IMAGE` with `perf` for `BOLT_RUNS` (default 15) runs at `BOLT_FREQ`
(default 50000) samples/s, converts with `perf2bolt`, and applies
`-reorder-blocks=ext-tsp -reorder-functions=hfsort -split-functions
-split-all-cold`.  On this host the hardware PMU is unavailable, so the
profile is basic IP samples and `perf2bolt --strict=0` is used.  Plain LTO
improves by 1.27x (3.87 -> 3.04 s) with unchanged UART and RSS; PGO is
already faster and BOLT regresses it by ~10%, so do not combine them.  Like
PGO, the result is workload-specific; `BOLT_DATA` skips profiling when an
fdata for the same binary exists.  `BOLT_CPU` (default `TRAIN_CPU` or core 2)
selects the training core.

### Multi-threaded build (opt-in)

```sh
# Default: T=1, unchanged layout ($OUT/model, $OUT/npc)
./release/build.sh --threads 1

# T=2: $OUT/model_t2, $OUT/npc_t2.  For NPC the script defaults to the
# least-bad skew owner map (not a speedup point) when no --partition is given.
./release/build.sh --threads 2 --partition bench/mt/owner_map_t2_skew.json

# Run under a user-supplied core set; --pin also sets GSIM_MT_PIN.
GSIM_MT_PIN=3,4 ./release/run.sh out/release/npc_t2 \
  /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
  --pin 3,4 --uart-out /tmp/npc.uart \
  --golden bench/data/stage2_golden_uart.bin --cycles 1510403

# PGO + MT trains with the T=N binary itself and rebuilds the same path
TRAIN_CPUS=3,4 ./release/build.sh --pgo --threads 2
```

`release/build.sh` validates `--threads 1..8`, warns and falls back to `auto`
if a named owner-map file is missing, and leaves the T=1 source and binary
byte-identical. `release/run.sh --pin LIST` only exports `GSIM_MT_PIN`; the
caller still supplies the core set with `taskset`. T=4 has no validated NPC
owner map, so it defaults to `auto` and is unverified (possibly slower).
On a parallel-friendly synthetic design the same MT build scales to 2.85x at
T=4 and 3.07x at T=8 with bit-identical output (`SYNTH-MT.md`); the NPC
negative result is design-dependent, not a failure of the MT execution model.

### Same-thread comparison with Verilator

Primary image, NPC, `bench.lock`, 3-round medians (MT values from
`MT-REPORT.md`; T=1 from the release gate):

| T | GSIM wall s | Verilator same T s | ratio (Verilator / GSIM) |
|---|---:|---:|---:|
| 1 | 3.904 | 12.76 | 3.27x |
| 2 | 5.002 | 9.68 | 1.94x |
| 2 vs Verilator T=4 | 5.002 | 7.01 | 1.40x |

MT is slower than its own T=1 (0.780x) but still well ahead of Verilator at
the same or a higher thread count. It is released **opt-in** and is not part
of the default performance claim.

Model generation command used by the script:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g128.json --cap 128 --out out/release/model \
  --dirty-regs --activation=maskor --lazy-pre --commit-changed
```

## Results

See `release/benchmark.md`. Headline (primary image, 1,510,403 cycles):

| build | wall s | vs Verilator GCC | vs Verilator clang | vs GSIM |
|---|---:|---:|---:|---:|
| release plain LTO (clang) | 3.4900 | 3.682x | 2.874x | 0.810x |
| release PGO (clang + v3) | 2.6588 | 4.834x | 3.772x | 1.064x |

The Verilator clang baseline is a fair-compiler rebuild of the Verilator
generated C++ model with `clang++ -O3`; see `release/verilator_clang.sh`.
It runs in 10.0221 s versus 12.7857 s for the prebuilt GCC Verilator binary.
The prototype-to-Verilator-clang ratio is therefore lower than the commonly
quoted prototype-to-prebuilt ratio; both are reported.

All three tested images pass UART/checksum/cycle correctness:

| image | cycles | plain LTO | clang PGO+v3 | best reference ratio (plain / PGO) |
|---|---:|---:|---:|---:|
| microbench | 1,510,403 | PASS | PASS | 2.577x / 3.424x |
| microbench variant | 1,685,195 | PASS | PASS | 2.526x / 3.344x |
| CoreMark 5 iter | 5,889,515 | PASS | PASS | 2.629x / 3.513x |

No tested image regressed by more than 3% against either release build. The
final gate and full tables are in `RELEASE.md` and `release/benchmark.md`.

## Files

- `build.sh` - model generation plus plain/GCC/PGO builds, with opt-in MT
  (`--threads N`, `--partition`, `--pin`).
- `run.sh` - run one image and check trap/cycles/UART golden; `--pin` sets
  `GSIM_MT_PIN` for MT binaries.
- `benchmark.md` - compiler-, flag- and image-labelled tables.
- `known-limitations.md` - scope, fairness caveats and negative results.
- `verilator_clang.sh` - rebuild the Verilator generated model with clang.
