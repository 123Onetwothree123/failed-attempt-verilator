# Lead baseline probe (2026-12-05)

One direct-NPC Verilator run, `taskset -c 0`, existing binary, no trace/difftest:

- binary:
  `.../0fc5d1.../ysyx_26030103_npc` (2.4 MB, `.text` 0x1c477c = 1,855,356 B)
- image:
  `am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin`
  (30,456 B, MicroBench `input *test*`)
- result: `HIT GOOD TRAP at pc = 0x0000000080003aa6`, cycles **1,510,403**,
  instructions 415,168, ipc 0.2749.
- wall ~12.8 s, user 12.728 s (matches the reported 12.72 s).
- program output is on **stderr** (the RTL `$fwrite` fd 2): 15 lines,
  513 bytes, sha256 `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`.
- harness stats are on stdout (144 lines, 4708 bytes).

The reported `1,744,054 cycles` does not match this image. Use the measured
1,510,403 for the A/B unless G3 finds a different image that reproduces it;
the 12.72 s wall does match this image.

## GSIM baseline (G3, same image, `-O3`, `CONFIG_GSIM_THREADS=1`)

- GSIM binary: `/home/abc/npc-gsim-bench/npc/build/065016.../623860.../gsim`
- generated model: one 26 MB `riscv32e_npc_SimTop0.cpp`, 266,249 lines
- `.text` of the gsim binary: 0x0c73e8 = 815,080 B
- one smoke run: wall 3.090 s, user 2.878 s, cycles 1,510,403,
  `HIT GOOD TRAP pc=0x80003aa6`, UART sha256 same `0a299bbf...`
- Verilator baseline (5 runs): median 13.36 s, min 13.294, max 13.370,
  user median 13.25 s.
- GSIM/Verilator smoke ratio: 13.36 / 3.09 = 4.32x. The historical 2.53 s
  and 5.03x were not reproduced on this host; the UART and cycles are exact.

Spike target: prototype median `< 6.68 s` (2x vs the measured 13.36 s
Verilator median), or `< 6.36 s` against the historical 12.72 s.
