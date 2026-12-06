# G2 status: execution model / codegen

Updated: 2026-12-05 (wide support round)
Branch: `g2-exec` (worktree `/home/abc/gsim-sv-proto-g2`)
Base: `e34b165` (M1) + this round's commit

## Done this round

- Wide values in `interp.py` (oracle) and `codegen.py`:
  - <= 64 bit: `uint64_t` path unchanged.
  - 65..128 bit: `unsigned __int128` (`gs_u128`), with `__int128` signed
    compare/div/rem and arithmetic shift.
  - > 128 bit: fixed-lane `GsimWide { uint64_t l[GSIM_LANES] }`, where
    `GSIM_LANES = ceil(max_width/64)` for the design (16 for the 1017-bit NPC
    queue; 3 for 129..192-bit designs). Add/sub/and/or/xor/not/neg/mul,
    shl/shr/sar (including wide shift counts), unsigned/signed div/rem,
    compare/eq, mux, concat, slice, sext/zext, replicate, reductions,
    reg_next, memory read/write are implemented.
  - Every result is masked to its IR width. Signed compare/div/rem sign-extend
    from the operand width. Shifts of at least the width return 0, or the sign
    fill for `sar`, matching the interpreter.
  - All op classes seen in the NPC IR are covered; `unsupported` still aborts.
- Wide top ports: width > 64 uses `std::array<uint64_t, GSIM_LANES>` accessors.
  Added `gsim_port_lane_count` / `gsim_port_get_lane` / `gsim_port_set_lanes`
  and kept low-word `gsim_port_get` / `gsim_port_set` for the G4 trace driver.
- `fwrite` now honours G1's optional `enable` op (buffer is gated; commit emits
  only while the buffered enable is set). `display` remains always-on.
- G4 robustness bug fixed: an op that consumes an `unsupported` value no longer
  raises a Python `KeyError` from `read()`. Codegen emits a zero literal for
  that edge and the constructor aborts with the original G1 reason.
- New fixtures: `wide_65`, `wide_71`, `wide_128`, `wide_129`, `wide_1017`
  (add/sub/bitwise/not/neg/mul/shift/sar/mux/concat/slice/signed-lt/eq/redxor/
  zext/sext/replicate/reg/mem/const, off and on), plus
  `tests/unsupported_ref.ir.json` for the consumed-unsupported case.
- `docs/CODEGEN.md` updated for the wide ABI and limitations.

## Test results

- `python3 tests/run_all.py` -> `RESULT PASS failures=0 fixtures=13`
  (off cap 1 vs on cap 35 against `interp.py`, dormant profile run,
  both unsupported cases).
- G4 fixture-only: `python3 tests/diff/run_diff.py --no-g1-g2` -> 13/13.
- G4 full G1->G2->trace: `python3 tests/diff/run_diff.py` with
  `G4_G2_PKG=/home/abc/gsim-sv-proto-g2` -> `PASSED 13/13 cases`.
  (Run without an outer `flock`, per G4's README.)
- Generated wide fixtures compile with `g++ -O3 -std=c++17`.

## NPC IR codegen

Target: `/home/abc/gsim-sv-proto/out/npc.ir.json` (current final, 0 unsupported).

| metric | value |
|---|---|
| ops / vars | 163,621 / 25,278 |
| wide ops (>64) | 515 |
| ops >128 | 217 |
| max width | 1017 |
| groups (cap 35) | 5168 (avg 31.54, max 35, cut 0) |
| codegen wall / RSS | 2.23 s / ~305 MB |
| model.cpp / model.h | 15.27 MB / 180 KB |
| compile -O2 (object) | 72.2 s, ~1.72 GB RSS |
| compile -O3 (object) | 77.9 s, ~1.72 GB RSS |
| link with `bench/npc_main.cpp` | 0.68 s, exe 2.92 MB |

`/home/abc/gsim-sv-proto/out/npc_g1_check.ir.json` (unpruned check IR):
- codegen succeeds in 2.31 s (no Python traceback on consumed unsupported),
  model.cpp 16.44 MB.
- **114 unsupported ops remain** in that file (not 1007), all from G1's set;
  the constructor would abort with those reasons. The final `npc.ir.json` and
  `npc_g1_min_fixed.ir.json` have 0 unsupported.

## Remaining / blockers

- NPC functional correctness (M2) is not yet established. A 20,000-cycle smoke
  run of the linked prototype timed out before halt (expected for the 1.5 M
  cycle microbench) and its early UART bytes are not yet validated against the
  Verilator baseline. This needs the G4 `check_npc.py` run over a full image;
  it is not a width-support blocker.
- Wide performance is correctness-first: `GsimWide` always uses the global
  lane count, so 65-bit values in a 1017-bit design pay 16-lane operations.
  Specialize per-width or per-op if `proto-off`/`proto-35` measurements show it
  matters.
- `fwrite`/`display` format args and memory addresses wider than 64 bits are
  rejected at construction (G1 currently emits only `%c` with 8-bit args).

## Done flag

- Wide support: yes (65/71/128/129/1017 fixtures off/on pass).
- G4 consumed-unsupported robustness: yes.
- NPC IR generation/compile report: yes.
- M1: yes.
- M2 (NPC functional): no, open.
