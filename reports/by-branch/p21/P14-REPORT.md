# P14: bounded normalization passes on the Stage 1 IR

Date: 2026-12-06. Branch `p14`, worktree `/home/abc/gsim-sv-proto-p14`,
base P13 `8799d57`. Inputs: frozen Stage 1 N1 IR
`/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json` and the P13 census.

## TL;DR

**P14-B passes the gate.** Recognizing the 3,906 identity `casez` mux chains
created by the MULGPC multiplier compressors removes 23,436 live v1 ops before
EIR construction. EIR `F` drops 37.1%, groups drop 34.0%, `.text` drops 9.8%,
and the full NPC image is **+7.89% wall** (7 interleaved both-order rounds,
median; min +4.44%, max +10.68%). The 200k prefix is +4.34% and the second
image is +6.15%. A same-binary control is 1.0007x, so the effect is real.

**P14-A is neutral alone and harmful with B.** Removing 12,141 `zext` ops
drops EIR `F` by 9.6% (matching the P13 -9.8% bound) but wall is 0.998x.
Combined with B it lowers `F` another 1.2% and `M` by 25%, yet wall is 4.2%
*worse* than B alone: the removed casts were materialization boundaries, and
the EIR cost policy recomputes the exposed slices/adds (executed ops/cycle
16,484 vs 16,299). Keep extfold opt-in, do not ship it.

**P14-C has no headroom.** After B, dead/duplicate/constant candidates are all
zero; only 2 non-identity full case chains remain. Materializing shared `eq`
predicates is 8.6% slower (more nodes, more gating). No P14-C pass is added.

## Measurement protocol

- Builds: `flock /home/abc/gsim-probe/build.lock`,
  `memguard.sh 8 -- <build>`, one at a time, single translation unit.
- Runs: `flock /home/abc/gsim-probe/bench.lock`,
  `memguard.sh 6 -- taskset -c 23 <binary> <image>`.
- A/B: `bench/p14_ab.py`, one warm-up pair, then each round runs
  base/cand/cand/base; the round speedup is `sum(base)/sum(cand)`. Any run
  with `wall/user >= 1.15` is dropped. A same-binary control is run with the
  same harness.
- Correctness: 200k prefix UART sha `1d40202d...`, full 513-byte UART sha
  `0a299bbf...`, halt `0x80003aa6`, 1,510,403 cycles; second image
  `coremark5` UART sha `ee94ccc0...`.
- Memory (reported at the end): model peak RSS 136,076 KB; build peak RSS
  499,484 KB (baseline compile); lowest MemAvailable observed 9.15 GB.

## P14-A: extension folding (negative)

`extfold` removes a `zext` when every observing use is value-equivalent
(unsigned add/sub/mul, bitwise, `eq`/`ne`, unsigned ordered compare, mux,
shift amount, unsigned div/mod, `redor`/`redxor`, and `slice` whose range is
inside the source). It keeps `concat`, `replicate`, `redand` with a wider
argument, `sar`/shift values, and signed compares. It is opt-in
(`--passes ...,extfold,...`).

| metric | N1 | A only | delta |
|---|---:|---:|---:|
| v1 ops | 98,475 | 86,334 | -12,141 |
| v1 `zext` | 12,304 | 163 | -12,141 |
| EIR `F` | 126,536 | 114,450 | **-9.55%** |
| EIR `M` | 9,324 | 9,296 | -0.30% |
| groups (g192) | 795 | 723 | -9.1% |
| cut edges | 24,553 | 24,345 | -0.8% |
| `.text` | 1,004,785 | 991,967 | -1.3% |
| full wall | 1.000 | **0.998** | -0.2% |

The op target is met (12,304 -> 163, essentially FIRRTL's 509 PAD order) but
the casts are free in codegen and materialization-neutral. Below the per-item
1% wall gate; not enabled.

## P14-B: case/one-hot normalization (keep)

`casefold` identifies a mux chain
`mux(eq(x,c1),v1,...mux(eq(x,ck),vk,default))` and, when the mapping is the
identity for every value of `x`, replaces the root with `x`. It also collapses
a single `mux(eq(x,c),1,0)` to `eq` and `mux(eq(x,c),0,1)` to `ne`. The pass
is opt-in and defaults off.

Census of the 3,906 matches: all are width-2 `casez` results from the MULGPC
compressors, `{1'h0,a}+{1'h0,b}+{1'h0,c}`, whose case arms map `0,1,2` to
themselves and `default` to `3`. Each is 3 `eq` + 3 `mux`; the pass removes
23,436 live ops and DCE drops 3,931 now-dead case wires.

Recommended pipeline on the frozen N1 IR:

```sh
python3 -m gen.opt.run_opt \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/b2.opt.ir.json \
  --passes casefold,fold,simplify,cse,dce
```

| metric | N1 / base | B2 | delta |
|---|---:|---:|---:|
| v1 ops | 98,475 | 74,809 | **-24.0%** |
| v1 vars | 23,013 | 19,082 | -17.1% |
| v1 `eq` / `mux` | 14,360 / 26,466 | 2,642 / 14,705 | -81.6% / -44.4% |
| EIR `F` | 126,536 | 79,531 | **-37.1%** |
| EIR `M` | 9,324 | 9,208 | -1.2% |
| extra inline instances | 34,118 | 10,779 | -68.4% |
| groups (g192) | 795 | 525 | **-34.0%** |
| cut edges | 24,553 | 22,972 | -6.4% |
| `.text` | 1,004,785 | 906,337 | -9.8% |
| full NPC wall | 1.000 | **1.0789x** | +7.89% |
| 200k prefix wall | 1.000 | 1.0434x | +4.34% |
| coremark5 wall | 1.000 | 1.0615x | +6.15% |

Full NPC, 7 rounds (both orders, 28 measured runs): median 1.0789, min
1.0444, max 1.1068, all `wall/user < 1.06`. Prefix, 5 rounds: median 1.0434,
min 0.9996, max 1.0911. Coremark5, 3 rounds: median 1.0615, min 1.0560.
Same-binary control, 5 rounds: median 1.0007, range 0.994-1.013.

### Sharing predicates as fields (negative)

Forcing the EIR builder to materialize every `eq` with fanout >= 2
(`--extract`) trades inline instances for nodes:

| variant | F | M | groups | cut | text | wall vs B2 |
|---|---:|---:|---:|---:|---:|---:|
| B2 (inline) | 79,531 | 9,208 | 525 | 22,972 | 906,337 | 1.000 |
| extract `eq` fanout>=2 | 76,788 | 10,179 | 531 | 25,214 | 960,337 | **0.914x** |
| extract eq/and/or/not fanout>=2 | 72,214 | 11,665 | 532 | 24,511 | 954,863 | **0.928x** |

`F` falls but gating nodes and `.text` rise; both are 7-9% slower. Keep the
predicates inline.

## P14-A + B interaction (negative)

| variant | v1 ops | F | M | groups | cut | text | wall vs B2 |
|---|---:|---:|---:|---:|---:|---:|---:|
| B2 | 74,809 | 79,531 | 9,208 | 525 | 22,972 | 906,337 | 1.000 |
| A+B | 62,701 | 78,743 | 6,943 | 507 | 28,592 | 959,295 | **0.958x** |

Executed ops/cycle at 200k: base 19,694, B 16,299, A+B 16,484. The removed
`zext`s were acting as materialization boundaries; after removal the cost
policy inlines and recomputes 6,798 more slices and 4,534 more adds. Fewer
static ops and nodes but more executed work. Do not enable A with B.

## P14-C: stronger constant/CSE/pattern (no headroom)

Census after B2 (`bench/p14_census.py`):

| candidate | N1 | B2 |
|---|---:|---:|
| identity case chains | 3,906 | 0 |
| onehot / other full chains | 1 / 1 | 1 / 1 |
| nonconst full chains | 210 | 210 |
| partial case chains | 12,820 | 4,973 |
| duplicate pure ops | 0 | 0 |
| duplicate `eq(x,const)` | 0 | 0 |
| all-constant pure ops not folded | 0 | 0 |
| dead pure ops | 0 | 0 |
| low-slice narrowing candidates | 89 | 89 |

Existing `patterns`/`bits` after B2 change 74,809 -> 74,819 (no win); running
the full optimizer to a fixpoint on the raw IR gives 98,852 ops versus the
frozen N1's 98,475. There is no bounded P14-C pass to add. The remaining
difference to GSIM's 43,715 final ops is live Boolean minimization
(`mux`/`and`/`or`/`not`), not dead/duplicate/constant code.

The P14-C *target* is nevertheless met by P14-B when counted from the raw
extract: 163,621 -> 74,809 is **-54.3%**, slightly better than GSIM's -52.6%
(92,268 -> 43,715). The 41.3% figure was DCE alone; casefold supplies the
missing pattern reduction.

## Keep / revert

| item | result | action |
|---|---|---|
| P14-B `casefold` | +7.89% full, +4.34% prefix, +6.15% second image | **KEEP**, opt-in pipeline |
| P14-B predicate extraction | -8.6% vs B2 | not shipped |
| P14-A `extfold` | -0.2% alone; -4.2% with B | opt-in only, not enabled |
| P14-A+B | -4.2% vs B2 | not shipped |
| P14-C | no candidates | negative result |

Cumulative recommendation: base -> B2 = **+7.89% full NPC**, above the 3%
program gate. Casefold is safe to make the default normalization after
re-freezing the EIR and groups; P14 does not change the default artifacts.

## Reproduce

```sh
# candidate IR
python3 -m gen.opt.run_opt \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/b2.opt.ir.json \
  --passes casefold,fold,simplify,cse,dce

# EIR / groups / model / binary, with memguard 8 and build.lock
python3 bench/p14_build.py \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/mem-b2 --passes casefold,fold,simplify,cse,dce

# baseline for comparison
python3 bench/p14_build.py \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/mem-base --passes ""

# full / prefix / second image A/B (both orders, warmup, memguard 6)
python3 bench/p14_ab.py --baseline out/p14/mem-base/npc \
  --candidate out/p14/mem-b2/npc --rounds 7 --cpu 23 \
  --out bench/results/p14/final3-full-base-b2
python3 bench/p14_ab.py --baseline out/p14/mem-base/npc \
  --candidate out/p14/mem-b2/npc --rounds 5 --cycles 200000 --cpu 23 \
  --out bench/results/p14/final2-prefix-base-b2
python3 bench/p14_ab.py --baseline out/p14/mem-base/npc \
  --candidate out/p14/mem-b2/npc --rounds 3 --cpu 23 \
  --image bench/data/coremark5-riscv64gc-npc.bin \
  --golden ee94ccc0d61a6658c210f89ac84a9f4086c54e90b8c9ab5dea6a7bb83eb2ce35 \
  --out bench/results/p14/final2-coremark5-base-b2
```

Tests: `python3 tests/expr/run_tests.py` (5 suites, 13 fixtures, 17 P14
differential cases) and `python3 tests/run_all.py` both PASS.

## Artifacts

- `gen/opt/casefold.py` (new, default-off), `gen/opt/extfold.py` (new,
  default-off), `gen/opt/pipeline.py` default registry, `gen/opt/patterns.py`
  `dst=None` sort fix.
- `bench/p14_build.py`, `bench/p14_ab.py`, `bench/p14_census.py`,
  `tests/expr/test_p14.py`.
- `bench/results/p14/*.json`: A/B results, census, EIR op histograms, profile
  counters, metrics.
- `P14-PROGRAM.md`, `P14-REPORT.md`, `STATUS.md`.

## Memory report

| step | peak RSS | lowest MemAvailable |
|---|---:|---:|
| model run (base and B2) | 136,076 KB | 9.15 GB |
| B2 EIR build / group / codegen | 170,272 / 95,156 / 109,108 KB | 9.31 GB |
| B2 compile | 368,760 KB | 9.31 GB |
| baseline compile | 499,484 KB | 14.24 GB |

All builds used `memguard.sh 8`, all model runs `memguard.sh 6`; the lowest
observed available memory stayed above 9 GB, so the 6 GB stop line was never
approached.

## Closeout: casefold default and combined gate

### Frozen model

`casefold` is now the default model source. The frozen artifacts are:

```
out/stage1/npc-n1-casefold.ir.json   74,809 ops / 19,082 vars
out/eir/npc.eir.json                 F=79,531 M=9,208
out/eir/npc.groups.g192.json         525 groups, 22,972 cut edges
model.cpp                            5,574,220 B
model.cpp sha256                     09339be580e469d97b86c40965089d2c91b8097af7020272b097df6b1bb9337c
```

`gen/opt/pipeline.py` now lists `casefold` in the default registry; `extfold`
stays default-off. `release/build.sh` defaults to the new EIR/groups, so every
build configuration uses the casefold model. The 200k prefix, full image and
CoreMark5 UART are bit-identical to the prior model, and the 18 P14
differential cases plus the full expression suite pass.

### Combined gate

5 interleaved rounds on the primary image, 3 on the variant and CoreMark;
core 23, `memguard.sh 6`, `bench.lock`, `wall/user < 1.15`. Medians:

| config | microbench | variant 4x | CoreMark 5 | vs GSIM (primary) |
|---|---:|---:|---:|---:|
| Verilator GCC | 12.8515 | 14.2368 | 49.4118 | 0.223x |
| Verilator clang | 10.0290 | 11.1647 | 38.6648 | 0.286x |
| GSIM | 2.8722 | 3.2097 | 10.8843 | 1.000x |
| plain + casefold | 3.6612 | 4.1746 | 13.9594 | 0.785x |
| BOLT + casefold | 2.8752 | 3.2625 | 10.8602 | 0.999x |
| PGO + casefold | **2.7797** | **3.1565** | **10.4795** | **1.033x** |

Primary PGO and GSIM intervals do not overlap (2.754-2.809 vs
2.831-2.901). CoreMark PGO also beats GSIM (10.412-10.515 vs
10.804-10.924). BOLT ties GSIM on both. The PGO profile is the 200k primary
microbench profile; the variant and CoreMark PGO cells are cross-image. The
BOLT profile was resampled on the new binary (15 full runs, 50 kHz) and
deleted after the build.

Release decision: PGO+casefold is the fastest measured configuration
(2.780 s primary, 10.480 s CoreMark); plain+BOLT is the tie-with-GSIM
alternative (2.875 / 10.860); plain+casefold remains the portable default
build at 3.661 / 13.959. `RELEASE.md` and `release/benchmark.md` were updated
accordingly. The release gate condition (PGO <= 2.83 s) passed.
