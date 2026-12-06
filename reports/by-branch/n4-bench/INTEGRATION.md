# Integration runbook (lead)

This repo is the integration target. Worker branches are merged here; workers
do not merge each other and do not edit this tree.

## Current integrated pieces

- G3: `bench/run_one.py`, `bench/run_ab.py`, `bench/results/`.
- G4: `tests/sv/`, `tests/diff/`, `docs/SUBSET.md`, `docs/CORRECTNESS.md`.
- G1/G2: merged when their `STATUS.md` says the NPC IR / codegen is ready.

## Baseline (reproduced, current image)

- image: `am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin`
  sha256 `36410da9...`
- Verilator: median 13.33 s, 1,510,403 cycles,
  `HIT GOOD TRAP pc=0x80003aa6`, UART sha256 `0a299bbf...`
- GSIM: median 3.01 s, same cycles/UART/halt. See `STATUS-G3.md`.

Historical 12.72/2.53/1,744,054 is not reproducible with this image; use the
measured baseline for the go/no-go.

## M1 synthetic gate

1. Run G2's synthetic harness: `python3 gen/run_synth.py --ir tests/fixtures/simple.ir.json`
   (exact CLI in G2's `docs/CODEGEN.md`).
2. Run G4's fixture-only differential tests:
   `python3 tests/diff/run_diff.py --no-g1-g2` -> must stay 8/8.
3. Run G1->G2->G4 integration on at least one small SV case:
   set `G4_G1_CMD` and `G4_G2_CMD` per `tests/diff/README.md`, then
   `python3 tests/diff/run_diff.py`.
4. Off/on equivalence: regenerate the same IR with `--max-supernode 1` and
   `--max-supernode 35`; traces must match.

## M2 NPC gate

1. G1: `python3 ir/extract.py --top riscv32e_npc_SimTop --out out/npc.ir.json <json>`.
   `python3 bench/check_npc_ir.py out/npc.ir.json` must pass with zero
   unsupported ops.
2. Optional cone prune (lead integration): `python3 bench/prune_ir.py ...`.
3. G2: `python3 -m gen.codegen --ir out/npc.ir.json --out out/npc_model
   --max-supernode 35`.
4. Compile the NPC harness:
   `g++ -O3 -std=c++17 -Iout/npc_model out/npc_model/model.cpp bench/npc_main.cpp -o out/npc_proto`.
5. Run `out/npc_proto <image> --uart-out out/npc_proto.uart`; compare UART,
   halt PC/code, and cycles against the Verilator baseline.
6. Use G4's checker:
   `python3 tests/diff/check_npc.py --verilator-stdout ... --verilator-stderr ...
   --proto-stdout ... --proto-stderr ... --proto-uart out/npc_proto.uart`.

## M3 A/B

Use G3's runner:

```sh
python3 bench/run_ab.py \
  --image /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
  --baseline '<verilator binary> {image}' \
  --gsim '<gsim binary> {image}' \
  --prototype 'out/npc_proto {image} --uart-out {out}/uart.bin' \
  --runs 3 --cpus 2 \
  --sim-exe verilator=<verilator binary> \
  --sim-exe gsim=<gsim binary> \
  --sim-exe prototype=out/npc_proto \
  --out-dir bench/results/ab-proto
```

Run `proto-off` (`--max-supernode 1`) and `proto-35` separately. The
`proto-off` vs Verilator delta is the IR/codegen cost; `proto-35` vs
`proto-off` is the gating gain.

Decision:

- median `< 6.66 s` (2x vs measured 13.33 s) -> continue;
- `6.66-11.1 s` (1.2-2x) -> explain the gap, continue only with a concrete fix;
- `> 11.1 s` or correctness failure -> stop and report.
