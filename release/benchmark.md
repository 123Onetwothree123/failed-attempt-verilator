# Release benchmark tables (P14 casefold; P14b g128 default)

## P14b: group-cap rescan on the casefold model

P14b re-scanned group cap / settle-chunk / activation after the casefold
model shrank from F=126,536 to 79,531. The selected point is
**g128 / chunk 4 / maskor** (761 groups, 25,034 cut edges, `.text` 950,743
plain). Measurements are primary-image, interleaved under one `bench.lock`,
core 23, `memguard.sh 6`, `wall/user < 1.12`; every run bit-identical.

| build | rounds | base wall s | candidate wall s | speedup |
|---|---:|---:|---:|---:|
| plain LTO, full image | 5 | 3.5957 | 3.5140 | 1.0233 |
| clang PGO + v3, full image | 5 | 2.7541 | 2.7003 | 1.0222 |
| 200k prefix, clean paired | 4 | 0.5418 | 0.5274 | 1.0275 |

The PGO baseline in the A/B is the P14 g192 binary (same-session median
2.7541 s; P14's release-table median was 2.7797 s). The same-binary control
measured 1.0014x. `chunk 8` won the prefix/plain screen (1.0252 full plain)
but fell to 1.0035x after PGO retraining; `chunk 2` PGO was 1.0134x.
Branch activation and caps >= 224 were slower and were not promoted. Full
detail is in `P14B-REPORT.md`.

### Final gate vs GSIM (g128)

Primary: 5 interleaved rounds; variant/CoreMark: 3 rounds. Same lock/core/
memguard discipline, `wall/user < 1.15`. Ratios are `GSIM / config`.

| image | build | wall s | min/max | vs GSIM |
|---|---|---:|---|---:|
| primary | GSIM | 2.8286 | 2.7980/2.8617 | 1.000x |
| primary | plain g128 | 3.4900 | 3.4479/3.5004 | 0.8105x |
| primary | BOLT g128 | 2.7682 | 2.7550/2.7723 | 1.0218x |
| primary | PGO g128 | **2.6588** | 2.6293/2.6867 | **1.0639x** |
| variant 4x | GSIM | 3.1733 | 3.1705/3.1845 | 1.000x |
| variant 4x | BOLT g128 | 3.1748 | 3.1725/3.1821 | 0.9995x |
| variant 4x | PGO g128 | **3.0538** | 3.0250/3.0613 | **1.0391x** |
| CoreMark 5 | GSIM | 10.6945 | 10.6707/10.7712 | 1.000x |
| CoreMark 5 | BOLT g128 | **10.5145** | 10.5128/10.5472 | **1.0171x** |
| CoreMark 5 | PGO g128 | **10.0053** | 9.9745/10.0577 | **1.0689x** |

Primary PGO and BOLT intervals are both disjoint from GSIM. PGO is 6.0%
less wall (1.0639x). On the variant BOLT ties GSIM (overlapping intervals)
while PGO is disjoint at 1.0391x; on CoreMark both are disjoint. The BOLT
profile was resampled on the g128 binary (15 runs, 50 kHz, 2.80 M samples)
and deleted after the gate.

## P14 (historical): casefold gate on g192

P14 made `casefold` the default model source and re-ran the release gate on
the new EIR/groups. `model.cpp` is 5,574,220 B,
sha256 `09339be580e469d97b86c40965089d2c91b8097af7020272b097df6b1bb9337c`;
EIR F=79,531 M=9,208; 525 groups (cap 35 / 192 ops, 22,972 cut edges).

All wall times are seconds on one pinned core (core 23), interleaved inside a
single `bench.lock` trial, with `memguard.sh 6` and `wall/user < 1.15` on
every run. Ratios are `reference / config`, so larger is faster for the
config. Primary is a 5-round median (`min, max` in brackets); variant and
CoreMark are 3-round medians. Every cell passed UART, halt PC/code and cycle
checks.

Host: Intel Core Ultra 9 275HX, 24 cores, WSL2 kernel 6.18.33.1.
Compilers: clang 23.1.5, GCC 16.2.1.

## Builds

| build | compiler | flags | `.text` B | binary B | sha256 |
|---|---|---|---:|---:|---|
| plain + casefold | clang++ 23.1.5 | `-O3 -flto -std=c++17` | 906,337 | 968,976 | `611d959d...` |
| BOLT + casefold | clang++ 23.1.5 | plain LTO + `-Wl,--emit-relocs` + BOLT | 527,831 hot + 400,321 cold + 906,337 old | 6,313,472 | `e02cb24b...` |
| PGO + casefold | clang++ 23.1.5 | `-O3 -std=c++17 -march=x86-64-v3` + 200k profile | 1,090,041 | 1,173,360 | `475b2342...` |
| Verilator GCC (prebuilt) | g++ 16.2.1 | NPC build, `-O3` | 1,853,308 | 2,458,248 | -- |
| Verilator clang (fair) | clang++ 23.1.5 | model sources `-O3 -std=c++20`, GCC harness objects | 1,601,025 | 2,213,160 | `0ee16cd5...` |
| GSIM | prebuilt | -- | 816,104 | 878,064 | -- |

The PGO profile is the first 200,000 cycles of the primary microbench image
for all three images; the variant and CoreMark numbers are cross-image. The
BOLT profile is a fresh 15-run / 50 kHz profile of the new plain binary, also
used cross-image. The old BOLT profile was not reused.

## Image A: microbench

`microbench-riscv64gc-npc.bin` (30,456 B, sha256 `36410da9...b9ea9`),
1,510,403 cycles, UART 513 B sha256 `0a299bbf...7b76e5e`, halt
`0x80003aa6` code 0.

| build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---:|---|---:|---:|---:|
| Verilator GCC | 12.8515 | 12.6317/12.9213 | 1.000x | 0.780x | 0.223x |
| Verilator clang | 10.0290 | 9.9142/10.1035 | 1.281x | 1.000x | 0.286x |
| GSIM | 2.8722 | 2.8314/2.9013 | 4.474x | 3.492x | 1.000x |
| **plain + casefold** | **3.6612** | 3.5994/3.6844 | **3.510x** | **2.739x** | **0.785x** |
| **BOLT + casefold** | **2.8752** | 2.8174/2.8928 | **4.470x** | **3.488x** | **0.999x** |
| **PGO + casefold** | **2.7797** | 2.7540/2.8091 | **4.623x** | **3.608x** | **1.033x** |

PGO and GSIM primary intervals do not overlap: PGO 2.754-2.809, GSIM
2.831-2.901. BOLT ties GSIM (0.999x). PGO is the fastest measured config.

## Image B: microbench variant 4x

`bench/data/microbench_variant_test4x.bin` (18,896 B, sha256
`607ab683...915df`), 1,685,195 cycles, UART 310 B sha256
`9a43e64a...f47643`, halt `0x800017a6` code 0.

| build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---:|---|---:|---:|---:|
| Verilator GCC | 14.2368 | 14.1879/14.3869 | 1.000x | 0.784x | 0.225x |
| Verilator clang | 11.1647 | 11.1126/11.1716 | 1.275x | 1.000x | 0.287x |
| GSIM | 3.2097 | 3.1942/3.2313 | 4.436x | 3.478x | 1.000x |
| **plain + casefold** | **4.1746** | 4.1612/4.1927 | **3.410x** | **2.674x** | **0.769x** |
| **BOLT + casefold** | **3.2625** | 3.2577/3.2716 | **4.364x** | **3.422x** | **0.984x** |
| **PGO + casefold** | **3.1565** | 3.1496/3.1815 | **4.510x** | **3.537x** | **1.017x** |

The variant is a cross-image PGO/BOLT point (both trained on primary).

## Image C: CoreMark 5 iterations

`bench/data/coremark5-riscv64gc-npc.bin` (21,952 B, sha256
`b69ff1ab...972e9`), 5,889,515 cycles, UART 457 B sha256
`ee94ccc0...2ce35`, halt `0x80001daa` code 0.

| build | wall s | min/max | vs V-GCC | vs V-clang | vs GSIM |
|---|---:|---|---:|---:|---:|
| Verilator GCC | 49.4118 | 49.0975/49.4879 | 1.000x | 0.783x | 0.220x |
| Verilator clang | 38.6648 | 38.5376/39.0414 | 1.278x | 1.000x | 0.281x |
| GSIM | 10.8843 | 10.8055/10.9236 | 4.539x | 3.552x | 1.000x |
| **plain + casefold** | **13.9594** | 13.7724/14.0478 | **3.540x** | **2.770x** | **0.780x** |
| **BOLT + casefold** | **10.8602** | 10.8002/10.9401 | **4.551x** | **3.560x** | **1.002x** |
| **PGO + casefold** | **10.4795** | 10.4115/10.5154 | **4.716x** | **3.690x** | **1.039x** |

PGO and GSIM CoreMark intervals do not overlap: PGO 10.412-10.515, GSIM
10.805-10.924.

## Summary

| config | microbench | variant 4x | CoreMark 5 |
|---|---:|---:|---:|
| plain + casefold | 3.6612 | 4.1746 | 13.9594 |
| BOLT + casefold | 2.8752 | 3.2625 | 10.8602 |
| PGO + casefold | **2.7797** | **3.1565** | **10.4795** |

Plain+casefold is the portable default. PGO+casefold is the fastest measured
configuration; plain+BOLT is a tie-with-GSIM alternative for hosts where PGO
training is not wanted. See `RELEASE.md` for reproduce commands and
limitations.

## Raw data

- `bench/results/p14/gate-primary/gate.json`
- `bench/results/p14/gate-variant/gate.json`
- `bench/results/p14/gate-coremark5/gate.json`
- `bench/results/p14/final3-full-base-b2/ab.json`
- `bench/results/p14/final2-prefix-base-b2/ab.json`
- `bench/results/p14/final2-coremark5-base-b2/ab.json`
