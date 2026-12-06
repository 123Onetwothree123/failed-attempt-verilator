# RELEASE: GSIM-style NPC model (single-thread default, MT opt-in)

Status: P14b kept the P14 casefold model source and re-scanned codegen on it.
The release default is **g128 / settle-chunk 4 / maskor**; P14's g192 is
2.2% slower on the full image (plain and PGO). The portable default build is
`clang++ -O3 -flto` on the casefold EIR. The fastest measured configuration
is clang PGO + x86-64-v3: in the final interleaved g128 gate it ran 2.6588 s
against GSIM 2.8286 s (**1.0639x, 6.0% less wall**, disjoint 5-round
intervals). BOLT g128 ran 2.7682 s (**1.0218x**, also disjoint); plain g128
ran 3.4900 s (0.8105x). No upstream Verilator change and no PR. The default
binary, model source and performance claim are single-threaded;
`release/build.sh --threads N` is an extra, opt-in build.

## P14b update (current default)

P14 merged as `e3f6540` with the casefold model (`F=79,531`, `M=9,208`) but
kept the codegen constants tuned on the old 126,536-op model. P14b re-ran the
group-cap / settle-chunk / activation scan on the casefold shape and selected
**g128 / chunk 4 / maskor**:

| comparison | rounds | speedup vs g192 default | bit-identical |
|---|---:|---:|---|
| 200k prefix, clean paired | 4 | 1.0275 (min 1.0194) | yes |
| full NPC, plain LTO | 5 | 1.0233 (min 1.0204) | yes |
| full NPC, clang PGO retrained | 5 | 1.0222 (min 1.0121) | yes |

The PGO control (same g192 binary on both sides) measured 1.0014x, and
`chunk 8` lost its plain-LTO advantage after retraining (1.0035x), so chunk 4
is the shipped point. See `P14B-REPORT.md` for the full 36-point screen,
negative results (branch activation, caps >= 224), and the three-image
correctness check.

P14b build metrics (clang 23.1.5):

| build | flags | `.text` B | binary B | sha256 |
|---|---|---:|---:|---|
| plain g128/4/maskor | `-O3 -flto -std=c++17` | 950,743 | 1,018,488 | `96a32146...` |
| BOLT g128/4/maskor | plain LTO + `-Wl,--emit-relocs` + fresh BOLT | 557,050 hot + 415,402 cold + 950,743 old | 6,316,880 | `28cf69b9...` |
| PGO g128/4/maskor | `-O3 -std=c++17 -march=x86-64-v3` + 200k profile | 1,103,081 | 1,190,112 | `8cbd3a09...` |

### Final gate: g128 vs GSIM

Primary image: 5 interleaved rounds; variant and CoreMark: 3 interleaved
rounds. One `bench.lock` per image, core 23, `memguard.sh 6`, every run
`wall/user < 1.15`. Ratios are `GSIM / config`, so larger is faster for the
config. Every cell matched UART, halt PC/code and cycle count (the harness
extracts GSIM's UART too).

| image | build | wall s | min/max | vs GSIM |
|---|---|---:|---|---:|
| primary | GSIM | 2.8286 | 2.7980/2.8617 | 1.000x |
| primary | plain g128 | 3.4900 | 3.4479/3.5004 | 0.8105x |
| primary | BOLT g128 | **2.7682** | 2.7550/2.7723 | **1.0218x** |
| primary | PGO g128 | **2.6588** | 2.6293/2.6867 | **1.0639x** |
| variant 4x | GSIM | 3.1733 | 3.1705/3.1845 | 1.000x |
| variant 4x | BOLT g128 | 3.1748 | 3.1725/3.1821 | 0.9995x |
| variant 4x | PGO g128 | **3.0538** | 3.0250/3.0613 | **1.0391x** |
| CoreMark 5 | GSIM | 10.6945 | 10.6707/10.7712 | 1.000x |
| CoreMark 5 | BOLT g128 | **10.5145** | 10.5128/10.5472 | **1.0171x** |
| CoreMark 5 | PGO g128 | **10.0053** | 9.9745/10.0577 | **1.0689x** |

Primary: PGO 2.6293-2.6867 vs GSIM 2.7980-2.8617, BOLT 2.7550-2.7723 vs
GSIM: both intervals are disjoint from GSIM. PGO is 6.0% less wall than GSIM
(1.0639x throughput) and BOLT 2.1% less (1.0218x). Variant: PGO is disjoint
(1.0391x); BOLT is a statistical tie (0.9995x, intervals overlap). CoreMark:
both are disjoint, PGO 1.0689x and BOLT 1.0171x. The BOLT profile was
resampled on this g128 binary (15 runs, 50 kHz, 2.80 M samples) and deleted
after the gate; the g192 BOLT profile was not reused.

## Model source (P14b)

`release/build.sh` regenerates the model from
`out/eir/npc.eir.json` + `out/eir/npc.groups.g128.json` with
`--dirty-regs --activation=maskor --lazy-pre --commit-changed
--settle-chunk 4`. The P14 `casefold` pass is applied to the frozen Stage 1
N1 IR before the EIR is built; the frozen IR is
`out/stage1/npc-n1-casefold.ir.json`.

```
model.cpp 5,762,548 B
sha256 65183ac370c989c51322695a526a4664fb49a1da42d87b35b45448e6a27c847e
EIR F=79,531 M=9,208 (M_comb 6,485, M_state 2,717)
groups 761 (cap 35 nodes / 128 ops, 25,034 cut edges)
v1 74,809 ops / 19,082 vars (from 98,475 / 23,013)
```

The previous frozen model was P14 g192: 525 groups, 22,972 cut edges,
`model.cpp` 5,574,220 B, `.text` 906,337 B. The g192 file stays in the tree
as `out/eir/npc.groups.g192.json` for historical reproduction; it is no
longer the build default.

## Configurations

- **plain + casefold** (portable default build): `clang++ -O3 -flto
  -std=c++17`; no profile, no `-march`. 3.4900 s primary (P14b g128 gate).
  Plain variant/CoreMark were not retimed after the cap change.
- **clang PGO + casefold** (current best): `clang++ -O3 -std=c++17
  -march=x86-64-v3` plus a 200k clang profile trained on the primary
  microbench image. 2.6588 s / 3.0538 s / 10.0053 s in the g128 gate
  (primary measured, variant/CoreMark cross-image). Host-specific ISA and
  workload-specific profile.
- **plain + casefold + BOLT**: the plain LTO binary with
  `-Wl,--emit-relocs`, a fresh 15-run / 50 kHz profile of the *g128* binary,
  and BOLT `ext-tsp + hfsort + split-all-cold`. 2.7682 s / 3.1748 s /
  10.5145 s. The profile was deleted after the gate.
- **GCC PGO backup** (not remeasured with P14): `g++ -O3 -std=c++17` plus a
  200k GCC profile, no `-march`.

The PGO numbers on the variant and CoreMark images are **cross-image**: the
profile is always the primary microbench 200k profile. BOLT is trained on the
primary new binary and also used cross-image.

## Final gate (P14, historical)

The table below is the P14 casefold gate on g192, kept for history. The
current g128 gate is above; P14b retimed all three images for that gate.

P14 protocol: primary image 5 interleaved rounds under one `bench.lock`,
core 23, `memguard.sh 6`, every run `wall/user < 1.15`. Variant/CoreMark: 3
interleaved rounds. Median (min/max) wall seconds; ratios are
`reference / config`, so larger is faster for the config. All cells passed
UART, halt PC/code and cycle checks.

| image | build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---|---:|---|---:|---:|---:|
| microbench | Verilator GCC | 12.8515 | 12.6317/12.9213 | 1.000x | 0.780x | 0.223x |
| microbench | Verilator clang | 10.0290 | 9.9142/10.1035 | 1.281x | 1.000x | 0.286x |
| microbench | GSIM | 2.8722 | 2.8314/2.9013 | 4.474x | 3.492x | 1.000x |
| microbench | **plain + casefold** | **3.6612** | 3.5994/3.6844 | **3.510x** | **2.739x** | **0.785x** |
| microbench | **BOLT + casefold** | **2.8752** | 2.8174/2.8928 | **4.470x** | **3.488x** | **0.999x** |
| microbench | **PGO + casefold** | **2.7797** | 2.7540/2.8091 | **4.623x** | **3.608x** | **1.033x** |
| variant 4x | Verilator GCC | 14.2368 | 14.1879/14.3869 | 1.000x | 0.784x | 0.225x |
| variant 4x | Verilator clang | 11.1647 | 11.1126/11.1716 | 1.275x | 1.000x | 0.287x |
| variant 4x | GSIM | 3.2097 | 3.1942/3.2313 | 4.436x | 3.478x | 1.000x |
| variant 4x | **plain + casefold** | **4.1746** | 4.1612/4.1927 | **3.410x** | **2.674x** | **0.769x** |
| variant 4x | **BOLT + casefold** | **3.2625** | 3.2577/3.2716 | **4.364x** | **3.422x** | **0.984x** |
| variant 4x | **PGO + casefold** | **3.1565** | 3.1496/3.1815 | **4.510x** | **3.537x** | **1.017x** |
| CoreMark 5 | Verilator GCC | 49.4118 | 49.0975/49.4879 | 1.000x | 0.783x | 0.220x |
| CoreMark 5 | Verilator clang | 38.6648 | 38.5376/39.0414 | 1.278x | 1.000x | 0.281x |
| CoreMark 5 | GSIM | 10.8843 | 10.8055/10.9236 | 4.539x | 3.552x | 1.000x |
| CoreMark 5 | **plain + casefold** | **13.9594** | 13.7724/14.0478 | **3.540x** | **2.770x** | **0.780x** |
| CoreMark 5 | **BOLT + casefold** | **10.8602** | 10.8002/10.9401 | **4.551x** | **3.560x** | **1.002x** |
| CoreMark 5 | **PGO + casefold** | **10.4795** | 10.4115/10.5154 | **4.716x** | **3.690x** | **1.039x** |

Primary-image config ordering: PGO 2.780 < BOLT 2.875 < plain 3.661. The PGO
and GSIM primary intervals do not overlap (PGO 2.754-2.809, GSIM
2.831-2.901); PGO is 3.3% faster than GSIM. BOLT ties GSIM (0.999x). CoreMark
PGO also beats GSIM (1.039x, intervals 10.412-10.515 vs 10.805-10.924).

## Build metrics

| build | compiler | flags | `.text` B | binary B | sha256 |
|---|---|---|---:|---:|---|
| plain + casefold | clang++ 23.1.5 | `-O3 -flto -std=c++17` | 906,337 | 968,976 | `611d959d...` |
| BOLT + casefold | clang++ 23.1.5 | plain LTO + `-Wl,--emit-relocs` + BOLT | 527,831 hot + 400,321 cold + 906,337 old | 6,313,472 | `e02cb24b...` |
| PGO + casefold | clang++ 23.1.5 | `-O3 -std=c++17 -march=x86-64-v3` + 200k profile | 1,090,041 | 1,173,360 | `475b2342...` |
| Verilator GCC | prebuilt | NPC build, `-O3` | 1,853,308 | 2,458,248 | -- |
| Verilator clang | clang++ 23.1.5 | model sources `-O3 -std=c++20` | 1,601,025 | 2,213,160 | `0ee16cd5...` |
| GSIM | prebuilt | -- | 816,104 | 878,064 | -- |

Model-run peak RSS is 136,076 KB; the P14 builds stayed above 9.15 GB
available. The BOLT binary is sparse on disk (6.3 MB apparent); do not strip
or copy it without preserving sparseness.

## Reproduce

```sh
# portable default: plain clang -O3 -flto on the casefold model
./release/build.sh

# current best: clang PGO + x86-64-v3, trained on the primary image
TRAIN_IMAGE=/path/to/microbench.bin \
  ./release/build.sh --pgo --clang --march=x86-64-v3

# tie with GSIM: BOLT on the new plain binary (fresh profile)
TRAIN_IMAGE=/path/to/microbench.bin BOLT_RUNS=15 BOLT_FREQ=50000 \
  ./release/build.sh --bolt

# portable clang PGO without -march
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo

# no-v3 GCC PGO backup
TRAIN_IMAGE=/path/to/image.bin ./release/build.sh --pgo --gcc

# correctness check
./release/run.sh out/release/npc /path/to/image.bin \
  --uart-out /tmp/uart.bin --golden bench/data/stage2_golden_uart.bin \
  --cycles 1510403
```

`--no-lto` disables LTO; `--lto` forces it on (PGO+LTO measured 4-6% slower
and is not a release config). `--bolt` is T=1 only and must not be stacked on
PGO. `OUT`, `MODEL`, `EIR`, `GROUP_FILE`, `BUILD_LOCK`, `TRAIN_IMAGE`,
`TRAIN_CYCLES`, `TRAIN_CPU`, `TRAIN_CPUS`, `BOLT_DATA`, `BOLT_RUNS`,
`BOLT_FREQ`, `BOLT_CPU` and `LLVM_PROFDATA` are environment overrides.

Fair Verilator baseline:

```sh
SRC=/home/abc/ysyx-workbench/npc/build/.../obj_dir_ysyx_26030103_npc \
OUT=/abs/path/out/release/verilator-clang ./release/verilator_clang.sh
```

## Multi-threading (opt-in, pre-P14 model)

The MT measurements below used the pre-P14 model and are kept as historical
context; they were not remeasured with casefold. T=1 remains the default.

```sh
./release/build.sh --threads 1
./release/build.sh --threads 2 --partition bench/mt/owner_map_t2_skew.json
GSIM_MT_PIN=3,4 ./release/run.sh out/release/npc_t2 /path/to/image.bin \
  --pin 3,4 --uart-out /tmp/uart.bin \
  --golden bench/data/stage2_golden_uart.bin --cycles 1510403
TRAIN_CPUS=3,4 ./release/build.sh --pgo --threads 2
```

| T | GSIM wall s | Verilator same T s | ratio (Verilator / GSIM) |
|---|---:|---:|---:|
| 1 | 3.904 | 12.76 | 3.27x |
| 2 | 5.002 | 9.68 | 1.94x |
| 2 vs Verilator T=4 | 5.002 | 7.01 | 1.40x |

MT is opt-in and slower than its own T=1 on NPC; on a synthetic 32-bank design
the same build reaches 2.85x at T=4 and 3.07x at T=8 with bit-identical output
(`SYNTH-MT.md`).

## Known limitations

- **`-march=x86-64-v3` is host-specific.** v3 is the AVX2 baseline; the plain
  build has no `-march` and is portable. `v4` SIGILLs on this CPU.
- **PGO is workload-specific.** The profile is the first 200k cycles of the
  primary microbench image. CoreMark and variant are cross-image measurements;
  they did not regress and PGO still beat GSIM on CoreMark, but do not assume
  transfer to another RTL design.
- **BOLT is workload-specific too**, but P11 measured 1.26-1.28x transfer on
  the variant and CoreMark images. The P14 BOLT profile is a fresh 15-run
  profile of the new binary; the old profile was not reused.
- **Verilator clang baseline is a partial rebuild.** `verilator_clang.sh`
  recompiles the generated `V*` sources with `clang++ -O3` and relinks against
  GCC-compiled harness objects.
- Scope: 2-state, single-clock, synthesizable subset; no timing, DPI, 4-state,
  multi-clock, VPI or traces.
- MT on NPC is opt-in and slower than its own T=1; see `MT-REPORT.md`.

## Artifacts

- `RELEASE.md` (this file), `release/benchmark.md`
- `release/build.sh`, `release/run.sh`, `release/verilator_clang.sh`
- `P14-REPORT.md`, `P14B-REPORT.md`, `STATUS.md`
- `bench/results/p14/gate-{primary,variant,coremark5}/gate.json`
- `bench/results/p14/final*-*/ab.json`, `census-*.json`, `metrics-*.json`
- `bench/p14b_build.py`, `bench/p14b_pair.py`, `bench/p14b_screen.py`,
  `bench/p14b_pgo.py`
- `out/stage1/npc-n1-casefold.ir.json`, `out/eir/npc.eir.json`,
  `out/eir/npc.groups.g128.json` (default), `out/eir/npc.groups.g192.json`
  (P14 historical)
