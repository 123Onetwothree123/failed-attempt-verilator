# P14 program: bounded normalization passes on the Stage 1 IR

Date: 2026-12-06. Branch `p14`, worktree `/home/abc/gsim-sv-proto-p14`,
base P13 `8799d57`. Inputs are the frozen Stage 1 N1 IR and the P13 census.

## Goal

Turn the P13 upper bounds into measured wall changes with three opt-in
normalization passes on the v1 IR:

- P14-A extension folding: drop `zext` where the consumer's value semantics do
  not depend on the zero-extension (`zext(zext)`, `zext(sext)`, `zext(const)`,
  `zext(slice)` into unsigned arithmetic). Upper bound -9.8% of EIR `F`.
- P14-B case/one-hot normalization: recognize case-lowering
  `mux(eq(x,c), ...)` chains and remove identity mappings; share remaining
  decode predicates. Upper bound -21.9% of EIR op traffic.
- P14-C stronger constant/CSE/pattern: census the remaining candidates first,
  then implement only the ones with a measured target.

No default behavior changes. Every pass is enabled only by an explicit
`--passes` list; the shipped `out/eir/npc.eir.json` and the release build are
not touched.

## Measurement protocol

- Worktree only; build under `flock /home/abc/gsim-probe/build.lock`; timing
  under `flock /home/abc/gsim-probe/bench.lock` on `taskset -c 23`; discard any
  run with `wall/user >= 1.15`.
- Baseline and candidate are built through the identical pipeline:
  `gen.eir.build --policy cost` -> `gen.eir.group --cap 35 --cap-ops 320`
  (or the release g192 groups) -> `gen.eir.codegen` with the release flags ->
  `clang++ -O3 -std=c++17 -flto`.
- Correctness: 200k prefix UART sha `1d40202d...`, full 513-byte UART sha
  `0a299bbf...`, halt `0x80003aa6`, 1,510,403 cycles.
- Report `F`, `M`, groups, cut edges, `.text`, wall, and `wall/user`.
