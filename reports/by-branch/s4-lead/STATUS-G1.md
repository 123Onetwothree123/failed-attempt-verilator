# G1 status -- graph extractor / IR

Branch: `g1-graph`. Worktree: `/home/abc/gsim-sv-proto-g1`.
State: **done** for the Stage 0 deliverables. NPC IR has zero unsupported ops,
the G4 differential suite passes 13/13, and the G4 unsupported suite passes
5/5.

## Deliverables

- `ir/extract.py` -- Verilator `--json-only` netlist -> `gsim-sv-ir` v1.
- `ir/validate.py` -- strict validator for the invariants in `docs/IR.md`.
- `ir/tests/sv/` + `ir/tests/cases/` + `ir/tests/run_tests.py` -- 11 synthetic
  SV cases, each extracted, validated, executed by a small IR interpreter, and
  compared with Icarus Verilog on the same deterministic trace.
- `out/npc.ir.json` -- full NPC graph.
- `out/npc.stats.json` -- counts, histogram, wall time, RSS, JSON size.

## Final NPC extraction

```sh
cd /home/abc/gsim-sv-proto-g1
python3 ir/extract.py ir/tmp/obj/Vriscv32e_npc_SimTop.tree.json \
  --top riscv32e_npc_SimTop --out out/npc.ir.json --stats-out out/npc.stats.json
python3 ir/validate.py out/npc.ir.json
```

Output: `IR-OK out/npc.ir.json: 25278 vars, 163621 ops, 22510 drivers`.

| metric | value |
|---|---|
| design | `riscv32e_npc_SimTop` |
| vars | 25,278 |
| inputs / outputs | 10 / 179 |
| regs / memories | 2,752 / 6 |
| drivers | 22,510 |
| ops | 163,621 |
| max width | 1,017 |
| unsupported | 0 |
| extraction wall | 2.40 s |
| peak RSS | 394 MB |
| `out/npc.ir.json` | 19,483,236 bytes |
| IR sha256 | `cde34f9ce322e6f3f4bd96a00ef7b71bc3b1a4a62f8a8f997278f14478fa4463`; deterministic across runs |

Op histogram:

```json
{"add":8500,"and":9311,"concat":1319,"const":615,"eq":19303,"fwrite":1,
 "ge":195,"gt":146,"le":7,"lt":312,"mem_read":7,"mem_write":6,"mul":17,
 "mux":54922,"ne":80,"neg":6,"not":7694,"or":5584,"redand":1669,
 "redor":1373,"reg_next":2752,"replicate":110,"sar":30,"shl":252,"shr":289,
 "slice":33211,"sub":555,"var":2758,"xor":39,"zext":12558}
```

The 6 memories are 1 x `16777216x64` plus five small Chisel RAMs; 7 reads and
6 writes match their port counts (the large memory has two read ports).

## Synthetic suite

```sh
cd /home/abc/gsim-sv-proto-g1
python3 ir/tests/run_tests.py
```

`11/11 passed`: `add_mux`, `reg_reset`, `concat_slice`, `signed_arith`,
`shifts`, `mem_rw`, `case_casez`, `wide` (97-bit), `hier_multi`
(two child instances), `blocking_nba` (NBA old-value rule),
`comb_temps` (blocking temp read/write chains). The runner uses Icarus
Verilog as an independent oracle; no `flock` is taken around it.

## G4 integration checks

G4 worktree at `g4-semantics` (9cf49be/7e5dadd). G2 was taken from the clean
commit `e34b165` via `git archive` into `/tmp/opencode/g2-e34b165`; the G2
worktree itself has uncommitted local changes that were not used.

Unsupported subset:

```sh
cd /home/abc/gsim-sv-proto-g4
python3 tests/diff/check_unsupported.py \
  --extractor /home/abc/gsim-sv-proto-g1/ir/extract.py
```

`PASSED 5/5`: `async-reset`, `dynamic-lvalue`, `latch`, `negedge-clock`,
`timing`.

Differential suite (run_diff takes its own build lock; do not wrap it):

```sh
cd /home/abc/gsim-sv-proto-g4
G4_G1_CMD='python3 tests/diff/g1_extract.py --sv {sv} --ir {ir} --top {top}' \
G4_G2_CMD='python3 tests/diff/g2_build.py --pkg /tmp/opencode/g2-e34b165 \
  --ir {ir} --out {work}/g2 --model {model} --compare {compare}' \
python3 tests/diff/run_diff.py
```

`PASSED 13/13`: `always_star`, `arith_signed`, `blocking_nba`,
`casez_priority`, `comb_multiwrite`, `concat_slice`, `dormant_branch`,
`if_case`, `mem_rw`, `pipeline`, `reset_mux`, `sext_mixed`, `unary_reduce`.

Cross-check on the final NPC IR with the G2 reference interpreter and
partitioner (clean `e34b165`): loads in 0.44 s, 2 reset steps run, partition is
5,168 groups, average 31.54 ops, max 35, zero cut edges.

## Fixes relevant to the G4 findings

- Union-find aliasing: drivers/reg_nexts are built and stored per canonical
  variable, so child port aliases no longer report `no driver`.
- Block-local automatic variables (`INITIALAUTOMATICSTMT`, `declsp`) are
  collected per block with unique names; `CRESET` reads as 0. This fixes
  `blocking_nba`'s `unresolved varref t`.
- A VAR is state only if it has an `ASSIGNDLY` target; combinational temporaries
  are SSA wires. Blocking reads consult the in-block value map.
- Every non-continuous block is visited once, so pure memory-write blocks and
  side effects are not dropped.
- Dynamic RHS part-selects keep the full source base (`shr` then `slice`).
- `case`/`casez` item priority is source order; the default is the fallback,
  not an outermost mux. `casez` wildcard masks are applied at full width.
- Unsupported cases now emit specific reasons: `async-reset`,
  `negedge-clock`, `timing` (source scan of always-block files), `latch`
  (definite-assignment analysis of `always_comb`/`always @*`), and
  `dynamic-lvalue` for non-constant lvalue part-selects.

## Known gap / interface note

`fwrite` in IR v1 has no enable field. The NPC UART `$fwrite` is guarded by
`io_wrValid`-style logic inside `UART16550_Verification`; the frozen schema
cannot express that guard, so `out/npc.ir.json` emits the required
`fwrite(fd=2, "%c")` unconditionally. The NPC harness contract reads UART from
top-level `uart_tx_valid`, not from `$fwrite`, so this is not on the A/B
correctness path. If the lead wants side-effect fidelity, add an optional
`enable` op id to `fwrite` in IR v2; the extractor already has the guard
condition available in the source AST.

`timing` detection reads the design source files named by the `.tree.meta.json`.
For a bare `.tree.json` with no meta/source files, timing cannot be detected
from the `--no-timing` JSON because Verilator removes the delay node.

`ir/tmp/` still contains the handoff-generated 47 MB netlists plus the
`--json-flat` experiment; they are unchanged and were used as the extraction
input.
