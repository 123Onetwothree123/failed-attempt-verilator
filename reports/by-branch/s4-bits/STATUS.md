# S4-C bit-level activation: instrumentation-only runtime miss count

Date: 2026-12-05. Worker: S4-C (`s4-bits`), worktree
`/home/abc/gsim-sv-proto-s4bits`, base `master` @ `47c82eb`.

Status: **NO-GO. STOP rule triggered.** Runtime group-level skipped work is
**29.92 ops/cycle = 0.146% of A** on the full image, far below the 3% threshold.
The flag stays opt-in/default-off; no production split is implemented.

## 1. Deliverable

`gen/eir/codegen.py` gains `--profile-bitmiss` (default off). With the flag off
the generated model is byte-identical to the frozen Stage 2 model:

| file | sha256 |
|---|---|
| `model.cpp` (default, this codegen) | `b8889a79431f1c9e7d7c6dfb82b457581c7da7a9ec283bfdafa5d24f58aebd5a` |
| `model.h` (default, this codegen) | `8439439d5743d43d05f22ddfdf6b51ec46e031a66a7908c319e8bcb4457d3c8a` |
| `out/stage2/final/model_plain/model.cpp` | `b8889a79431f1c9e7d7c6dfb82b457581c7da7a9ec283bfdafa5d24f58aebd5a` |
| `out/stage2/final/model_plain/model.h` | `8439439d5743d43d05f22ddfdf6b51ec46e031a66a7908c319e8bcb4457d3c8a` |

`cmp` passed for both files. All counters are side effects; model values are
unchanged.

The instrumentation computes, per group, the used-bit mask of every field leaf
in its member expressions and sink trees (same dataflow as
`bench/stage4_census.py`). At every field change it XORs old/new (lanes for
wide/`gs_u128` values), clears a per-cycle `would_skip` bitmap for consumer
groups whose mask intersects the change, and at end of cycle counts the still-set
groups that were actually entered. Edge misses are counted per
(field, consumer-group) edge with the group's static ops.

## 2. Frozen inputs (copied, sha256)

| file | sha256 |
|---|---|
| `out/eir/npc.eir.json` | `6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3` |
| `out/eir/npc.groups.g320.json` | `c152102bf3b211d2bc515e19a34a24af32067bd8bc8850fad40d5598e9132eed` |

## 3. Exact commands

```sh
cd /home/abc/gsim-sv-proto-s4bits
mkdir -p out/stage4/s4bits bench/results/stage4/s4bits
cp /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
   /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json out/eir/

# default-off byte-identity
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g320.json --cap 320 \
  --out out/stage4/s4bits/check_default --dirty-regs
cmp out/stage4/s4bits/check_default/model.cpp \
    out/stage4/s4bits/baseline_model/model.cpp
cmp out/stage4/s4bits/check_default/model.h \
    out/stage4/s4bits/baseline_model/model.h

# instrumented model
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g320.json --cap 320 \
  --out out/stage4/s4bits/model --dirty-regs --profile-bitmiss
flock /home/abc/gsim-probe/build.lock \
  g++ -O3 -std=c++17 -Iout/stage4/s4bits/model \
  out/stage4/s4bits/model/model.cpp bench/npc_main.cpp \
  -o out/stage4/s4bits/npc_bitmiss

IMG=/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin

# 200k prefix
GSIM_BITMISS_DUMP=bench/results/stage4/s4bits/prefix.bitmiss \
  flock /home/abc/gsim-probe/build.lock taskset -c 6 \
  out/stage4/s4bits/npc_bitmiss "$IMG" 200000 \
  --uart-out bench/results/stage4/s4bits/prefix.uart

# full image (one run)
GSIM_BITMISS_DUMP=bench/results/stage4/s4bits/full.bitmiss \
  flock /home/abc/gsim-probe/build.lock taskset -c 6 \
  out/stage4/s4bits/npc_bitmiss "$IMG" \
  --uart-out bench/results/stage4/s4bits/full.uart

python3 bench/stage4_bits_analyze.py \
  --dump bench/results/stage4/s4bits/full.bitmiss --a 20513.8 --top 20 \
  --out bench/results/stage4/s4bits/full.analysis.json
python3 bench/stage4_bits_analyze.py \
  --dump bench/results/stage4/s4bits/prefix.bitmiss --a 20513.8 --top 20 \
  --out bench/results/stage4/s4bits/prefix.analysis.json
```

Build: g++ 16.2.1, `-O3 -std=c++17`, 65 s, under the build lock. Runs were
serialized by `flock /home/abc/gsim-probe/build.lock`, pinned to core 6,
`free -g` available 19 GB before each step. Instrumented model source
9,699,711 B (`model.cpp`) / 5,336 B (`model.h`); instrumented fields 7,036,
field->group edges 22,688.

## 4. Correctness

| run | result |
|---|---|
| full | `HIT GOOD TRAP pc = 0x80003aa6, cycles = 1510403`, exit 0 |
| full UART | 513 B, sha256 `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e` |
| prefix | `GSIM_PROTO timeout cycles=200000` |
| prefix UART | 80 B, sha256 `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274` |

Both match the Stage 2/3 golden values.

## 5. Runtime counters

A reference: 20,513.8 executed primitive ops/cycle (P1 profile,
`full.summary.json`). Cycles include the 3,827 image-load/reset steps before the
benchmark (1,514,230 vs 1,510,403 benchmark cycles).

| metric | full image | 200k prefix |
|---|---:|---:|
| instrumented cycles | 1,514,230 | 203,827 |
| group skip entries | 185,590 | 25,657 |
| **group skip ops** | **45,298,504** | **6,104,704** |
| **group skip ops/cycle** | **29.92** | **29.95** |
| **group skip % of A** | **0.146%** | **0.146%** |
| group skip entries/cycle | 0.123 | 0.126 |
| edge misses (field,group) | 416,250,739 | 42,147,475 |
| edge-miss ops | 119,334,479,305 | 12,031,358,906 |
| edge-miss ops/cycle | 78,809 | 59,027 |

The edge counter is an audit number, not an additive bound: it credits the
whole group's static ops for every missed (field,consumer) edge on every
change, so the same group is counted many times and the total exceeds A
(384% of A). The decisive group counter deduplicates per cycle and is what the
STOP rule uses: **0.146% < 3% -> NO-GO.**

The static census predicted this: 24 narrow edges exist over fields that ever
change, but the fields with the largest narrow-read edge misses are the wide
pipeline/address values (`ALUResult`, `PCReg`, `VAddress`, `Rs1Data`,
`requestAddressReg`), whose consumer groups read 5-147 other state fields. The
clean-split fields (`pmpcfgReg_0/1`, `mcountinhibit`) have `changes = 0`, so they
produce no change events at all.

## 6. Top 20 groups by skipped ops (full image)

`ops` is the group's static ops; `skip ops` is the total group-ops credited over
the run; `skip entries` is the number of cycles in which the group was entered
with no intersecting read-bit change.

| rank | gid | ops | skip entries | skip ops | label |
|---:|---:|---:|---:|---:|---|
| 1 | 464 | 255 | 119495 | 30471225 | `cpu.LSU.IncomingWritePayload_2` |
| 2 | 497 | 213 | 46426 | 9888738 | `cpu.PLIC.wRegs_data` |
| 3 | 56 | 318 | 7405 | 2354790 | `cpu.LSU.DCache.casez_tmp_11` |
| 4 | 424 | 205 | 5960 | 1221800 | `cpu.BitsReg_1_ALUCtrl` |
| 5 | 55 | 300 | 2361 | 708300 | `cpu.LSU.DCache.storeCacheable` |
| 6 | 426 | 270 | 854 | 230580 | `cpu.idu.FPDecoderModule.opMode` |
| 7 | 98 | 298 | 430 | 128140 | `cpu.GPR.io_ReadDATA1` |
| 8 | 517 | 94 | 1205 | 113270 | `ram.UART.rxQueue_6` |
| 9 | 429 | 117 | 368 | 43056 | `cpu.BitsReg_1_BranchA` |
| 10 | 57 | 249 | 170 | 42330 | `cpu.LSU.DCache._GEN_9` |
| 11 | 19 | 310 | 116 | 35960 | `cpu.xbar.StreamW_1` |
| 12 | 430 | 53 | 675 | 35775 | `cpu.BitsReg_1_Rs1Data` |
| 13 | 418 | 300 | 2 | 600 | `cpu.exu.MDUUnit.mulUnit.core._nextProduct_compressor_1323_IO_Out_0` |
| 14 | 500 | 288 | 2 | 576 | `cpu.arbiter._GEN_39` |
| 15 | 421 | 286 | 2 | 572 | `debug_arch_pc` |
| 16 | 505 | 286 | 2 | 572 | `cpu.exu.CSRUnit.pmuOpt.events_10` |
| 17 | 495 | 170 | 2 | 340 | `cpu.PLIC.bRegs_response` |
| 18 | 59 | 318 | 1 | 318 | `cpu.LSU.DCache._GEN_435` |
| 19 | 9 | 317 | 1 | 317 | `cpu.exu.CSRUnit._csrAddressDecoder_io_valid` |
| 20 | 14 | 316 | 1 | 316 | `cpu.xbar.rBufferAvailable` |

The top two groups are 89% of all skipped ops, yet together they save only
26.7 ops/cycle (0.13% of A). Groups 3-20 each contribute < 5 ops/cycle.

## 7. Top fields by missed edges (full image)

All 20 top fields overall are 64-bit comb correction values inside the MDU
multiplier; each is read through a narrow bit mask by a consumer group that is
also activated by many other changing fields.

| rank | nid | kind | width | misses | miss ops | name |
|---:|---:|---|---:|---:|---:|---|
| 1 | 2361 | comb | 64 | 9559427 | 2462092102 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_5` |
| 2 | 2359 | comb | 64 | 9559247 | 2442016946 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_3` |
| 3 | 2341 | comb | 64 | 9039612 | 2746904256 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_31` |
| 4 | 2360 | comb | 64 | 9005129 | 2309493244 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_4` |
| 5 | 2403 | comb | 64 | 8272590 | 2356520460 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_14` |
| 6 | 2416 | comb | 64 | 8041582 | 2297940520 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_16` |
| 7 | 2332 | comb | 64 | 7925467 | 2033224110 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_1` |
| 8 | 2402 | comb | 64 | 7863431 | 2254060632 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_13` |
| 9 | 2373 | comb | 64 | 7319481 | 2007371138 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_6` |
| 10 | 2333 | comb | 64 | 7220507 | 1856431054 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_2` |
| 11 | 2374 | comb | 64 | 6985897 | 1911100696 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_7` |
| 12 | 2401 | comb | 64 | 6846924 | 1973957444 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_12` |
| 13 | 2417 | comb | 64 | 6797920 | 1930668516 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_17` |
| 14 | 2388 | comb | 64 | 6738058 | 1905797538 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_10` |
| 15 | 2344 | comb | 64 | 6723545 | 2055333935 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_33` |
| 16 | 2343 | comb | 64 | 6721553 | 2054507030 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_32` |
| 17 | 2336 | comb | 64 | 6677066 | 1964114916 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_27` |
| 18 | 2340 | comb | 64 | 6671124 | 2019337980 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_30` |
| 19 | 2415 | comb | 64 | 6654712 | 1925925670 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_15` |
| 20 | 2337 | comb | 64 | 6643934 | 1963937668 | `cpu.exu.MDUUnit.mulUnit.core.initialRowsAndCorrections_1_28` |

Top state fields (reg/input) by missed edges:

| rank | nid | kind | width | misses | miss ops | name |
|---:|---:|---|---:|---:|---:|---|
| 1 | 6650 | reg | 64 | 371678 | 69875464 | `cpu.BitsReg_2_ALUResult` |
| 2 | 9057 | reg | 64 | 179251 | 56284814 | `cpu.ifu.PCReg` |
| 3 | 6667 | reg | 64 | 134793 | 40842279 | `cpu.BitsReg_2_VAddress` |
| 4 | 6645 | reg | 64 | 105410 | 15179040 | `cpu.BitsReg_1_Rs1Data` |
| 5 | 7294 | reg | 64 | 104325 | 32331366 | `cpu.LSU.DCache.requestAddressReg` |
| 6 | 9210 | reg | 64 | 41355 | 7391610 | `ram.AWAddress` |
| 7 | 8739 | reg | 64 | 38936 | 10902080 | `cpu.SOCMasterBridge.WriteBurstShape_address` |
| 8 | 7296 | reg | 2 | 27773 | 8331900 | `cpu.LSU.DCache.requestOffsetReg` |
| 9 | 8727 | reg | 64 | 26142 | 8104020 | `cpu.SOCMasterBridge.ReadBurstShapes_0_address` |
| 10 | 6967 | reg | 64 | 8351 | 2588810 | `cpu.ICache.refillAddress` |
| 11 | 9025 | reg | 2 | 6428 | 1651996 | `cpu.exu.MDUInstQueue.Count` |
| 12 | 9027 | reg | 1017 | 1545 | 397065 | `cpu.exu.MDUInstQueue.Storage_0` |
| 13 | 9028 | reg | 1017 | 1538 | 395266 | `cpu.exu.MDUInstQueue.Storage_1` |
| 14 | 6688 | reg | 32 | 134 | 41540 | `cpu.BitsReg_Instruction` |
| 15 | 6666 | reg | 64 | 23 | 2783 | `cpu.BitsReg_2_StoreData` |
| 16 | 9209 | reg | 64 | 1 | 94 | `ram.ARAddress` |
| 17 | 3 | input | 64 | 0 | 0 | `ram_init_data` |
| 18 | 4 | input | 32 | 0 | 0 | `ram_init_index` |
| 19 | 5 | input | 1 | 0 | 0 | `ram_init_valid` |
| 20 | 6 | input | 1 | 0 | 0 | `reset` |

The census narrow-edge fields that change (`BitsReg_2_ALUResult`, `PCReg`,
`VAddress`, `requestAddressReg`, `refillAddress`, ...) all show large per-edge
misses, but the group counter shows those groups are almost never skippable
because another field they read changes in the same cycle.

## 8. Raw logs and artifacts

| path | content |
|---|---|
| `bench/results/stage4/s4bits/full.stderr` | trap line + `GSIM_BITMISS` summary |
| `bench/results/stage4/s4bits/full.bitmiss` | per-group + per-field dump |
| `bench/results/stage4/s4bits/full.analysis.json` | totals + top 20 tables |
| `bench/results/stage4/s4bits/full.uart` | 513 B golden UART |
| `bench/results/stage4/s4bits/prefix.stderr` | timeout line + summary |
| `bench/results/stage4/s4bits/prefix.bitmiss` | prefix dump |
| `bench/results/stage4/s4bits/prefix.analysis.json` | prefix totals + top 20 |
| `bench/results/stage4/s4bits/prefix.uart` | 80 B golden prefix UART |
| `out/stage4/s4bits/model/` | instrumented `model.cpp`/`model.h`/stats |
| `out/stage4/s4bits/npc_bitmiss` | instrumented binary |
| `out/stage4/s4bits/build.log` | build output |
| `out/stage4/s4bits/check_default/` | default-off byte-identity output |
| `out/stage4/s4bits/baseline_model/` | pre-change frozen default output |

## 9. Conclusion and next steps

- S4-C is **NO-GO**: runtime group-level skipped work is 29.92 ops/cycle
  (0.146% of A), 20x below the 3% stop threshold. The static census conclusion
  (no clean split) is confirmed on the full image.
- No production bit-level split is implemented. The `--profile-bitmiss` flag
  remains instrumentation-only and default-off.
- The runtime edge list confirms where the narrow reads are: the MDU multiplier
  correction fields and the wide pipeline/address registers. Any future attempt
  would have to split activation inside those groups, not at whole-group
  granularity, and that is the already-rejected sub-cone direction.
- Hand S4-C closed; no merge into `s4-lead`.
