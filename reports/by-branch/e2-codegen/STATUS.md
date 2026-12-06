# E2 status: EIR codegen

Updated: 2026-12-05. Branch `e2-codegen`, worktree
`/home/abc/gsim-sv-proto-s2e2`.

## Final candidate (Gate 1/2)

- EIR: E1 `out/eir/npc.eir.json` (M=9324, M_comb=6601, M_state=2717,
  R=2707, M_sink=6, F=126536), sha256
  `6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3`.
- Groups: E3 `out/eir/g320.json` (518 groups, cap-ops 320, E3 cut_edges
  23092; leaf-edge count 36144), sha256
  `c152102bf3b211d2bc515e19a34a24af32067bd8bc8850fad40d5598e9132eed`.
- Codegen: 8-bit active words, inline group bodies in `settle_cN`
  (`--settle-chunk 4`, the default), per-value width classes, compact
  per-class dirty register commit (`--dirty-regs`), CSE disabled
  (`--cse-max-ops 0`, the default).
- Full NPC, taskset -c 2: **5.987 / 5.995 / 6.012 s** (three runs; median
  5.995 s) versus Verilator 12.963 s = **2.16x**. UART 513 B sha
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  checksum `201d82f4a3363350`, halt pc `0x80003aa6`, good trap, cycles
  `1,510,403`.
- Profile: groups_checked 194.7/cyc, groups_active 103.7/cyc,
  ops 25,082/cyc (op-only tree ops per the EIR contract).
- `.text` 1,479,203 B; model.cpp 8.1 MB / 35,643 lines; compile ~54 s CPU.
- 200k UART prefix: PASS (80 B, nonzero, golden prefix); ~0.87 s.

Reproduce:

```sh
python3 -m gen.eir.codegen \
    --eir /home/abc/gsim-sv-proto-s2e1/out/eir/npc.eir.json \
    --groups /home/abc/gsim-sv-proto-s2e3/out/eir/g320.json --cap 320 \
    --out out/eir/model_final --profile --cse-max-ops 0 \
    --settle-chunk 4 --dirty-regs
g++ -O3 -std=c++17 -DGSIM_PROFILE -I out/eir/model_final \
    out/eir/model_final/model.cpp bench/npc_main.cpp -o out/eir/npc_final
taskset -c 2 out/eir/npc_final IMAGE --uart-out out/eir/uart_final.bin
```

## Correctness / fixtures

- Fixture harness `tests/eir_codegen/run_tests.py` compares the compiled model
  against an independent EIR reference (three-phase step, all nodes every
  settle). It now prints wide ports lane-accurately and captures
  stdout/stderr side effects.
- 14/14 fixtures PASS with the final defaults (chunk 4, CSE off), both with
  and without `--dirty-regs`: hand-written `min.eir.json` plus all E1 fixtures
  (`alu, bits, dormant, mem, reg_reset, side_effect, signed, simple,
  wide_65/71/128/129/1017`), cap 4, 30 cycles.
- Runs with cap 1/2/3/4/8, `--no-inline`, CSE on/off and dirty on/off also
  pass the hand-written fixture.

## Measured design choices

| lever | result |
|---|---|
| grouping | larger wins: g64 1.186 s, g128 1.103, g192 1.032, g256 1.046, g320 0.989 prefix (non-dirty) |
| low-F builders | lose: b2f2+g256 1.431 s, none+g256 1.568 s (more fields) |
| dirty commit (switch form) | loss: 1.63 s and +0.4 MB `.text` |
| dirty commit (compact per-class lists) | **win**: 0.88 s vs 1.00 s prefix; full 6.02 s |
| settle chunk 64/8/4/2 | 1.006 / 0.985 / 0.973 / 0.992 s non-dirty prefix; chunk 4 best with dirty |
| local CSE cap 8/16/all | 1.12 s vs 1.05 s; 12.9k ops saved but locals cost more |
| settle chunk 4 + dirty | 6.02 s full, Gate 2 >2x |

## Notes

- `--groups auto` uses E3's `partition` when importable, else a deterministic
  contiguous fallback. The candidate passes E3's g320 artifact explicitly
  because `auto` uses E3's default cap-ops (not the tuned 320).
- Commit-all remains the default reference path. Dirty commit is opt-in and
  was validated on the full NPC (exact UART/checksum/halt/cycles).
- `--cse-max-ops` defaults to 8 in the CLI for experiments; the candidate
  disables it.

## Next

1. Hand the candidate command and artifacts to the lead/E4 for the official
   3-round interleaved A/B.
2. If E3 publishes a final `npc.groups.json` with the same g320 stats, use it
   unchanged.
