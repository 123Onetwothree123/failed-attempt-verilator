# P17 status: EIR on a second real design (XiangShan mini-chisel6)

Branch `p17`, worktree `/home/abc/gsim-sv-proto-p17`, base `origin/master`
`3a1f501` (EIR backend + g192 release). Owner: P17.

## State: M1 and M2 complete (bit-identical); M3 not run

Final: the EIR model is bit-identical to Verilator on XiangShan
mini-chisel6 cmark -- 200k prefix 34 UART bytes, full 293,571 cycles 404
bytes, `cmp` against the reference passes. Root cause of the long
zero-retirement was the 0x10000000 DPI-C boot flash, not the datapath:
`FlashHelper.v` calls `flash_read(addr, out)`, the extractor dropped it and
`out` read 0. `--ext-flash-depth` plus a preloaded `__ext_flash` fixes it.
Details, reference trace and the fix are in `P17-M2-DIAGNOSIS.md`; the M3
`-O3`/PGO measurements were not run (rebuild box).

## M1

M1 done for XiangShan mini-chisel6 (cmark). Extraction passes the op gate
(1.05 M ops, 0 unsupported ops after the porting extensions) but the design
needs two backend extensions that NPC did not exercise:

1. **external (DPI-C) DRAM**: the 8 GiB SoC memory is `MemRWHelper`, four
   `ram_read`/`ram_write` DPI lanes. EIR has no external memory.
2. **DPI-C constants**: 26 Chisel `constantin` readers supply compile-time
   constants (`initial value = x_constantin_read()`), which the extractor
   dropped, leaving undriven vars.

Both are handled in this branch and the model builds; see the final state
above for M2.

## M1 measurements

| metric | XiangShan mini-chisel6 (`SimTop`) |
|---|---|
| Verilog source | RTLMeter `designs/XiangShan`, rev `8fae59b`; Chisel-generated `SimTop.v` 865,916 lines, 999 modules |
| Verilog->JSON | `verilator --json-only --no-timing`, 10.7 s, peak RSS 1.56 GB, JSON 424 MB + 70 MB meta |
| top | `SimTop` (clock/reset first two inputs; `difftest_uart_out_*` top outputs) |
| vars | 221,732 |
| ops | 1,047,735 (gate < 2 M) |
| regs / mems | 77,516 / 403 (402 RTL + `__ext_ram`) |
| inputs / outputs | 8 / 4 |
| max width | 32,768 |
| extraction | 34.0 s, peak RSS 8.96 GB, IR JSON 135 MB |
| unsupported ops | 0 with `--tolerate-unsupported`; raw reason list below |
| RTLMeter baseline | cmark 293,571 cycles, 83.57 s wall, 5.07 MB .text, v5.054 |

Raw unsupported reasons (52 ops, 0.005%, before tolerance):
`async-reset`, `dynamic-lvalue`, `negedge-clock`, `timing`,
`fwrite-format`, `partial lvalue SEL`, `unsupported statement LOOP`,
`unsupported statement STMTEXPR` (ram_write), 4x `FUNCREF` (ram_read +
constantin), `no driver` for `SimJTAG.TICK_DELAY`, flash/SDCard DPI helpers,
26 constantin `value` records, and 12 SRAM `array_*_ext.i` loop counters.

Every remaining tolerated item is either unused by cmark (JTAG, flash, SD
card, SDCardHelper) or a Verilator-internal constant record; the
memory, register and ALU graph is complete.

## Porting changes in this branch

- `ir/extract.py` (copy of G1, diff vs G1):
  - decode Verilator `AstNode::encodeName` in cell `modName` (`__05F` etc.).
  - `--dpi-const FILE`: DPI-C constant functions -> constants, including
    `initial x = f()` assignments.
  - `--ext-ram-depth N`: the global `ram_read`/`ram_write` DPI pair becomes a
    synthetic 64-bit memory `__ext_ram` (mem_read / mem_write with a mask).
  - `--tolerate-unsupported`: drop unknown statements/values (recorded in
    stats) so a partially-supported real design can be measured.
- `gen/ir.py`, `gen/eir/build.py`, `gen/eir/schema.py`, `gen/eir/codegen.py`:
  optional byte `mask` on `mem_write`, and `GsimModel::load_mem_raw(name,
  path)` to preload a memory from the test image.
- `bench/xs_main.cpp` (EIR harness), `bench/xs_verilator_main.cpp`
  (Verilator harness with the same contract).

Harness contract: 50 reset posedges (matching the RTLMeter tb's `#100` reset
at a 2-unit clock), then sample `difftest_uart_out_*` (0x0d skipped, as the
tb does). The DUT's DRAM is an 8 GiB mmap loaded with `program.bin` at index
0, exactly as RTLMeter `src/common/ram.cpp`.

## EIR build

| metric | value |
|---|---|
| EIR `F` tree ops | 1,083,419 |
| EIR `M` nodes | 164,117 (M_comb 86,307, M_state 77,524, M_sink 286) |
| groups g192 (cap 35 / cap-ops 192) | 8,216, cut edges 306,745 |
| codegen wall | 9.6 s, RSS 1.38 GB |
| model.cpp | 85,244,158 B |

## Update: masked/part-select SRAM writes

The first EIR run booted to 0 UART bytes vs the reference's 34 at 200k cycles.
Root cause: Chisel writes SRAMs as

```verilog
for (i=0;i<2;i=i+1)
  if (wmask[i]) ram[addr][i*256 +: 256] <= wdata[i*256 +: 256];
```

Verilator keeps this as `LOOP` + `SEL(ARRAYSEL, dynamic lsb)`. The G1
extractor dropped the whole statement, so **144 of 402 memories, including
every I-cache/D-cache/L2/L3 data and tag array, had reads and no writes**.
The core could not fetch or commit.

Porting fix in this branch:

- `ir/extract.py`: constant-trip-count `LOOP` unrolling, `SEL(ARRAYSEL)`
  lvalues (whole-element and masked part-select), and `MULS`.
- `gen/eir/*`: `mem_write` masks of any element width (per class), applied
  with `gs_masked_store`; full/part writes compose in sink order.
- `tests/p17/loop_mem.sv` + `check_extract.py`: minimal regression; the same
  construct produced zero mem_writes before the change and two masked writes
  now.

After the fix all 402 memories have writes (760 masked mem_writes), EIR
F=1,090,571 / M=165,706, 8,276 groups.

## M2 diagnosis (2026-12-06, later)

Added a read-only probe API (`gen.eir.codegen --probe-var NAME`,
`GsimModel::probe(i)`) and read both probed regs and arbitrary class-0 regs
via gdb (no rebuild for the latter).

Result: reset is released (`pipe_reset` 3->2->0), the reset vector reaches the
BPU (`io_reset_vector` = `0x10000000`, `ftb.s1_pc_dup_0` = `0x10000000`), but
**no frontend fire ever asserts**: `ifu.f0_fire`/`f1_fire`,
`ftb.io_s0_fire_1`/`s1_fire_1`, `ftq.bpu_in_fire` and every FTQ pointer are 0
from cycle 50 to 100; `ftb.s2_pc_dup_0` never advances, and the only memory
request is address 0 (`_GEN_0 = 0x70000000`). So the failure is the
frontend start-up handshake, not reset/DRAM/execution. Details:
`P17-M2-DIAGNOSIS.md`; probe list: `bench/xs_probes.txt`.

The NPC release hash is still `da14bec0...`; the probe/list additions are
opt-in.

## M3: stopped by decision

M3 stopped by decision: XiangShan capacity too large (1.05 M ops, 86.7 MB
single TU, 8.96 GB extraction peak, 5.45x slower than Verilator at -O1); the
M2 result is preserved. No -O3/LTO/PGO measurements were taken.
