# P17 M2 diagnosis: the frontend never fires -- root cause and fix

## Symptom

EIR model: `rob.instrCntReg == 0`, UART 0 B over 293,571 cycles, while
400-560 registers change per cycle and the DRAM image is byte-identical to
the reference.

## First correction: the quiet period is normal

The BPU contains a power-on SRAM reset FSM (`doing_reset`,
`powerOnResetState`, `_resetState`): the TAGE tables clear 2048 rows, one per
cycle. The Verilator reference is also silent for the first ~2100 cycles:

| reference cycle | event |
|---|---|
| 0-2100 | `ftb.s1_pc_dup_0 = 0x10000000`; no `*_fire` |
| 2101 | first BPU/IFU fire |
| 2152 | first commit, PC `0x10000000` |
| 2200 | PC `0x10000048`, `instrCnt = 1` |
| 2500 | PC `0x80001e76`, `instrCnt = 60` |
| 4023 | first UART byte |

The EIR model matches all of that (after the fix): `F2200 stallPC=0x10000048,
instrCnt=1`; `F2500 stallPC=0x80001e76, instrCnt=60`.

## Root cause: the 0x10000000 boot flash is a DPI-C harness memory

`XiangShan/src/common/flash.cpp` backs the `flash_read` DPI call with a 32 KiB
mmap whose first two words are a 3-instruction boot stub:

```
mem[0] = 0x01f292930010029b   // addiw t0,zero,1 ; slli t0,t0,0x1f
mem[1] = 0x00028067           // jr t0  -> 0x80000000
```

`FlashHelper.v` calls `flash_read(r_addr, r_data)`, a DPI **task with an
output argument**, inside `always @(posedge clock) if (r_en)`. The G1
extractor only knew `ram_read`/`ram_write`; it dropped the task and left
`helper.r_data` undriven (recorded as `no driver for
l_simMMIO.flash.DifftestFlash.helper.r_data`). Reads at `0x10000000`
returned 0, the core executed zeros and the predictor walked the PC to
0x40/0x80, so nothing ever retired.

## Fix

- `ir/extract.py`: `--ext-flash-depth N` creates a 64-bit memory
  `__ext_flash`; a `flash_read(addr, out)` task becomes
  `mem_read(__ext_flash, addr >> 3)` written to `out` as a clocked
  next-state (so `r_en` gating and the block merge apply normally). The
  scan also records `out` as a dly target, which fixes the undriven output.
- `bench/xs_main.cpp`: preload the two boot words with
  `set_mem("__ext_flash", 0/1, ...)`; `bench/xs_pipeline.sh` passes
  `--ext-flash-depth 4096`.

## Verification (bit-identical to Verilator)

| run | cycles | UART bytes | FNV | sha256 | first valid | wall | cycles/s |
|---|---:|---:|---|---|---:|---:|---:|
| Verilator reference | 293,571 | 404 | b83d75b4994f0b69 | 6ce758b0... | 4023 | 83.6 s | 3,513 |
| EIR -O1 200k prefix | 200,000 | 34 | ef5ed3c898eda5da | f5ff1d1f... | 4023 | 327.7 s | 610 |
| EIR -O1 full | 293,571 | 404 | b83d75b4994f0b69 | **6ce758b0...** | 4023 | 455.1 s | 645 |

`cmp out/xs-full.uart out/xs-ref-full.uart` passes; the full text ends with
`CoreMark Iterations/Sec 433`, as in RTLMeter. Peak model RSS 1,072 MB.

The model is 5.45x slower than Verilator at `-O1` (no `-O3 -flto`/PGO run:
outside this round's rebuild box).

## Reproduce

```sh
bench/xs_pipeline.sh json extract eir group codegen build
out/model-xs7/xs designs/xs-tests/cmark/program.bin 293571 --uart-out out/xs-full.uart
cmp out/xs-full.uart out/xs-ref-full.uart
```
