# Stage 4b status: maskor default, second image, g192

Date: 2026-12-06. Worker: S4b lead. Worktree
`/home/abc/gsim-sv-proto-s4b-lead`, branch `s4b-lead`, base master `b033698`.

## State

**Complete.** `maskor` is now the default activation; the recommended group
artifact is g192. Final plain `-O3` gate: **5.024 s, 2.540x Verilator,
0.571x GSIM**, golden. Commit-path maskor was measured at -20.3% and removed.

## Frozen inputs

| file | sha256 |
|---|---|
| `out/eir/npc.eir.json` | `6da3283d...` |
| `out/eir/npc.groups.g320.json` | `c152102b...` |
| `out/eir/npc.groups.g192.json` (new) | `2b112c92...` |
| `bench/data/microbench_variant_test4x.bin` | `607ab683...` |
| `bench/data/microbench_variant_test4x.uart` | `9a43e64a...` |

## 1. Second workload

Built from a copy of `am-kernels/benchmarks/microbench` (primary image
untouched): `BENCHMARK_LIST={qsort,queen,fib,15pz}`, `REPEAT=4`,
`ARCH=riscv64gc-npc`, `mainargs=test`.

| image | cycles | instructions | UART |
|---|---:|---:|---:|
| primary test (10 benchmarks) | 1,510,403 | 415,168 | 513 B |
| variant (4 x4) | 1,685,195 | 508,168 | 310 B |

branch vs maskor on the variant: byte-identical UART (`9a43e64a...`), same
cycles/instructions/trap.

Field change-rate (P1 `--profile-nodes`, same EIR/groups):

| image | field evals/cyc | field changes/cyc | rate |
|---|---:|---:|---:|
| primary | 1,082.8 | 147.2 | 0.1359 |
| variant | 1,085.0 | 144.3 | **0.1330** |

Isolated A/B (core 6, `bench.lock`, `wall/user <= 1.08`):

| comparison | rounds | baseline s | maskor s | speedup |
|---|---:|---:|---:|---:|
| variant, maskor+g320 vs branch+g320 | 3 | 6.7953 | 5.9880 | 1.1414x |
| variant, confirmation | 5 | 6.9205 | 6.0919 | 1.1363x |
| primary, maskor+g192 vs branch+g320 | 3 | 5.9840 | 5.1188 | 1.1626x |
| variant, maskor+g192 vs branch+g320 | 3 | 6.9926 | 5.8547 | 1.1914x |

## 2. Commit-path maskor (reverted)

`--activation-commit=maskor` made the dirty reg commit branchless. The reg
change branch is only 5.8-6.0% taken and predictable; the unconditional
activation loop loses.

| comparison | rounds | baseline s | candidate s | speedup |
|---|---:|---:|---:|---:|
| primary, maskor+g320 vs +commit-maskor | 3 | 5.2572 | 6.5993 | **0.7975x** |

Code and flag removed; the negative result is recorded.

## 3. Group rescan under maskor

200k prefix, 3 interleaved rounds:

| cap | prefix s | vs g320 |
|---|---:|---:|
| g64 | 0.7906 | 0.9275x |
| g96 | 0.7804 | 0.9396x |
| g128 | 0.7181 | 1.0212x |
| g192 | 0.7003 | 1.0471x |
| g256 | 0.7653 | 0.9582x |
| g320 | 0.7333 | 1.0000x |

Full NPC, 3 rounds vs g320:

| cap | baseline s | candidate s | speedup |
|---|---:|---:|---:|
| g192 | 5.3729 | 5.1339 | **1.0469x** |
| g128 | 5.3541 | 5.2699 | 1.0160x |

New metrics (maskor, full image, profile):

| cap | groups | C | A | G checked/active |
|---|---:|---:|---:|---:|
| g320 | 518 | 23,092 | 25,082.9 | 194.7 / 103.7 |
| g192 | 795 | 24,553 | 21,549.8 | 266.0 / 136.5 |

Adopted g192: `out/eir/npc.groups.g192.json`.

## 4. Final gate

`bench/results/stage4b/gate-clean/` (3 rounds, isolated core 6,
`wall/user <= 1.08`):

| simulator | wall median s | min/max | speedup |
|---|---:|---:|---:|
| Verilator | 12.761 | 12.724/12.920 | 1.00x |
| GSIM | 2.870 | 2.868/2.887 | 4.45x |
| **maskor+g192** | **5.024** | 5.016/5.060 | **2.540x** |

`.text` 1,457,185 B, model source 8,971,538 B, RSS 136,396 KiB (from the
Stage 4 build). Correctness: prefix 80 B sha `1d40202d...`, full 513 B sha
`0a299bbf...`, GOOD TRAP `0x80003aa6`, 1,510,403 cycles.

## 5. Default switch

Conditions met: two images no regression (1.141x/1.191x), full correctness,
13/13 EIR fixtures PASS, default output equals the maskor+g192 gate model
(binary sha `55cdbb1b...`) and is golden. `--activation` now defaults to
`maskor`; `--activation=branch` remains available. Default codegen output is
no longer byte-identical to Stage 2 `branch` by design.

## Commands

```sh
python3 -m gen.eir.group --eir out/eir/npc.eir.json \
    --out out/eir/npc.groups.g192.json --cap 35 --cap-ops 192
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 320 \
    --out out/stage4b/default-model --dirty-regs
g++ -O3 -std=c++17 -I out/stage4b/default-model \
    out/stage4b/default-model/model.cpp bench/npc_main.cpp \
    -o out/stage4b/npc_default
python3 bench/s4b_groupscan.py --models 'g64=...,...,g320=...' --rounds 3
python3 bench/s4_ab_trial.py --baseline ... --candidate ... --rounds 3 --cpu 6
```

## Raw results

- `bench/results/stage4b/img2-ab/`, `img2-ab-confirm/`
- `bench/results/stage4b/commit-ab-img1/`
- `bench/results/stage4b/groupscan/prefix/`, `full-g192/`, `full-g128/`
- `bench/results/stage4b/cumulative-img1/`, `cumulative-img2/`
- `bench/results/stage4b/gate-clean/` (final gate)
- `bench/results/stage4b/gate-matrix/` (contended; kept only as a discarded
  attempt)
