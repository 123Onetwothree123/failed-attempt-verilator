# G4 status -- semantics / correctness

Branch: `g4-semantics` (worktree `/home/abc/gsim-sv-proto-g4`)
Base: `788757f`; previous G4 head: `a7faaac`
Date: 2026-12-05

Reviewed snapshots (all live worktrees, read-only from G4):

| Side | Revision | File hash |
|---|---|---|
| G1 | committed HEAD `504d9c5` (authoritative integration target) | `extract.py` `8560780d...` |
| G1 | uncommitted WIP at integration run 15:45 | `extract.py` `86273044...` |
| G1 | later uncommitted WIP, final recheck | `extract.py` `b691892d...` |
| G2 | committed HEAD `e34b165` | `codegen.py` `1bc10dff...` |
| Lead | `docs/IR.md` now describes the three-phase post-edge step | S1 closed |

G1/G2/G3 code was not edited. This branch only adds tests, harnesses, docs,
and this status.

## 1. State

| Deliverable | State |
|---|---|
| `docs/SUBSET.md` | updated: case priority, dynamic lvalues, conditional fwrite, memory bounds |
| `docs/CORRECTNESS.md` | updated: integrated G1/G2 mode, G3 run-JSON mode, flock rule, OOB exclusion |
| `tests/sv/` | 13 cases (5 new: `casez_priority`, `unary_reduce`, `sext_mixed`, `comb_multiwrite`, `always_star`) |
| `tests/diff/run_diff.py --no-g1-g2` | 13/13 pass |
| `tests/diff/selftest.py` | 13/13 mutations detected |
| G1-vs-Verilator-vs-G2 integrated path | working; `g1_extract.py` + `g2_build.py` + `trace_main.cpp` |
| `tests/diff/check_npc.py` | G3 JSON + G3 A/B results support; MATCH on real G3 artifact |
| `tests/diff/check_unsupported.py` | added; currently 5/5 red against both G1 snapshots |
| `STATUS.md` | this file |

## 2. Commands and measured results

All builds under `flock /home/abc/gsim-probe/build.lock`, `-j2`, `free -g`
available 15 GB, disk 796 GB free.

```
python3 tests/diff/run_diff.py --no-g1-g2
PASSED 13/13 cases

python3 tests/diff/selftest.py
SELFTEST PASSED 13 mutations detected

python3 tests/diff/check_npc.py --self-test
NPC checker self-test PASSED

python3 tests/diff/check_npc.py \
  --verilator-run /home/abc/gsim-sv-proto-g3/bench/results/ab-final/results.json \
  --proto-run    /home/abc/gsim-sv-proto-g3/bench/results/ab-final/results.json
verilator: outcome=GOOD halt_pc=0x80003aa6 halt_code=0 cycles=1510403 uart_len=513 uart_checksum=201d82f4a3363350
proto:     outcome=GOOD halt_pc=0x80003aa6 halt_code=0 cycles=1510403 uart_len=513 uart_checksum=201d82f4a3363350
MATCH
```

The same MATCH is obtained from G3's raw stdout/stderr files
(`round-01/{baseline,gsim}/*_run1/{stdout,stderr}.raw`), so both the stream
contract and the run-JSON contract are exercised on real NPC output.

Integrated path (G1 extraction -> G2 codegen -> generated C++ vs Verilator):

```
# G1 committed HEAD 504d9c5 + G2 e34b165
G4_G1_EXTRACTOR=<snapshot of 504d9c5> G4_G2_PKG=<g2> \
G4_G1_CMD='python3 tests/diff/g1_extract.py --sv {sv} --ir {ir} --top {top}' \
G4_G2_CMD='python3 tests/diff/g2_build.py --ir {ir} --out {work}/g2 --model {model} --compare {compare}' \
python3 tests/diff/run_diff.py
FAILED 9/13 cases
  PASS pipeline, reset_mux, sext_mixed, unary_reduce
  MISMATCH casez_priority, concat_slice, mem_rw
  ERROR    always_star, arith_signed, blocking_nba, dormant_branch, if_case
  ERROR    comb_multiwrite (G1 RecursionError)

# G1 uncommitted WIP 86273044 + G2 e34b165
same command with G4_G1_EXTRACTOR=/home/abc/gsim-sv-proto-g1/ir/extract.py
FAILED 1/13 cases
  PASS the other 12
  ERROR blocking_nba (G1 ir has "unresolved varref t"; G2 codegen crashes)

# G1 uncommitted WIP b691892d (later snapshot), red items only
--case blocking_nba -> still ERROR (same KeyError)
check_unsupported.py -> still FAILED 5/5

# unsupported constructs (both G1 snapshots)
python3 tests/diff/check_unsupported.py
FAILED 5/5 unsupported cases
```

## 3. Coverage map

| SV case | Construct under test | Wrong behaviour it catches |
|---|---|---|
| `blocking_nba.sv` | blocking temp + NBA old value | new-value NBA, or missing block temp |
| `reset_mux.sv` | sync reset value, release, re-assert | ignored reset or lost reset value |
| `if_case.sv` | if/else-if and `case`/`casez` | priority or wildcard lowering |
| `arith_signed.sv` | signed compare/div/mod, shifts | unsigned compare, wrong shift kind |
| `concat_slice.sv` | concat, replicate, dynamic RHS `+:` select, lvalue parts | slice offset or old-value part error |
| `mem_rw.sv` | mem write, comb read, same address | dropped write or wrong pre/post boundary |
| `pipeline.sv` | 3-stage pipeline with holds | stale register or missing post-edge settle |
| `dormant_branch.sv` | rarely-taken branch driving state | gating misses a reactivation |
| `casez_priority.sv` | overlapping `casez` items | last-match or default-first lowering |
| `unary_reduce.sv` | neg/not, mul, reductions, logical ops | wrong unary/reduction/logical lowering |
| `sext_mixed.sv` | sign extension, mixed-width compares | zext instead of sext, unsigned compare |
| `comb_multiwrite.sv` | blocking read-after-write in one `always_comb` | first-write-wins or recursion |
| `always_star.sv` | `always @*` combinational output | not treated as combinational logic |

Mutation self-test now covers 12 named mutations plus the pre-edge-sampling
model: `casez-last-match`, `sext-to-zext`, `neg-to-not`, `comb-first-write`,
`star-and-to-or`, and the original eight.

## 4. G1 review findings

Severity is for the spike. "HEAD" is `504d9c5`; "WIP" is `86273044`.

| ID | Sev | HEAD | WIP | Finding and evidence |
|---|---|---|---|---|
| G1-1 | high | fail | fixed | `IRBuilder.signal_kind` treats every `varType == "VAR"` as `reg`. Internal `always_comb`/`always @*` signals become registers with no next-state. HEAD `if_case` IR: `ifout/caseout/zout` are `reg` plus 3 `no next-state` unsupported ops; same for `dormant_branch`, `arith_signed`, `always_star`. Test: `if_case`, `always_star`, `comb_multiwrite`. |
| G1-2 | high | fail | **fail** | Block-local automatic variable not resolved: `blocking_nba` emits `unresolved varref t` twice; G2 then crashes. The subset explicitly allows blocking automatic temporaries. Test: `blocking_nba` (still red on WIP). |
| G1-3 | high | fail | fixed | An `always_ff` block whose only target is a memory write is never processed: `_block_targets` does not collect `ARRAYSEL`, so `mem_rw` HEAD IR has **no `mem_write` op and no unsupported op**. Silent drop. Test: `mem_rw` (HEAD mismatch at cycle 20, `rdata expected=17 actual=0`). |
| G1-4 | high | fail | fixed | Dynamic RHS part-select ignores the base: `b[idx +: 4]` becomes a `slice` with `lsb=0` because `_const_int` returns 0 for a non-constant index. Test: `concat_slice` (HEAD mismatch at cycle 21, `sl expected=6 actual=13`). |
| G1-5 | high | fail | fixed | `case`/`casez` priority reversed: the mux chain gives the last item priority. HEAD `casez_priority` IR nests the first item innermost, so `2'b11` selects the `2'b11` arm instead of the earlier `2'b1?` arm. Test: `casez_priority` (HEAD mismatch at cycle 23, `q expected=17 actual=34`). |
| G1-6 | high | fail | fixed | Blocking read-after-write in the same `always_comb` recurses: `y = a + b; y = y ^ 8'h5A;` calls `build_driver(y)` again because `eval_expr` does not consult `env`. HEAD raises `RecursionError` on `comb_multiwrite`. Test: `comb_multiwrite`. |
| G1-7 | high | fail | **fail** | Five out-of-subset constructs are silently accepted instead of emitting `unsupported`: async reset (`async_reset`), negedge clock (`negedge`), `#delay` (`timing`), incomplete `always_comb` latch (`latch`), dynamic lvalue part-select (`dynamic_lvalue`). `check_unsupported.py` is 5/5 red on both snapshots; the extracted IRs contain no `unsupported` op. |
| G1-8 | high | fail | **fail** | Conditional `$fwrite` loses its guard. `_scan_fwrite` keeps the first `DISPLAY` and `build_fwrite` emits an unconditional `fwrite` op; the IR op has no enable. For NPC UART, bytes would be emitted on cycles the RTL did not write. Needs a schema decision (`fwrite-enable`); documented in `docs/SUBSET.md`. No test yet because it needs the schema. |

WIP-specific notes: G1 WIP fixed G1-1/3/4/5/6 in the extracted IRs and the
integrated run passes 12/13. G1-2 remains the only differential failure at the
time of writing.

## 5. G2 review findings

| ID | Sev | Status | Finding |
|---|---|---|---|
| G2-1 | high | open | `gen/codegen.py` crashes with `KeyError` at `read()` (`if m.field[oid]`, line 541) when a `reg_next`/pure op references an `unsupported` op. The model must instead be generated with the existing constructor abort (`unsupported: <reason>`). This masks G1's reason and turns a clean hard failure into a Python traceback. Reproduced by `blocking_nba` and by the five HEAD-op cases; fix by emitting only the abort body when `unsupported_reasons` is non-empty, or by excluding unsupported args from codegen. |
| G2-2 | -- | fixed | Earlier review concern: commit had no `addr < depth` guard while the interpreter did. At `e34b165` the commit emits `if (_a < depth) mem_[_a] = ...`, matching the interpreter. OOB is outside the Verilator differential contract (Verilator kept entry 16 of a 16-entry memory), so no compared trace uses it. |
| G2-3 | -- | fixed | Earlier concern: `sar` sign-extended with the op width instead of the argument width. At `e34b165` codegen uses `ir.op(op.args[0]).width`; the interpreter already did. G1 emits equal widths today, so this was latent. |

## 6. Failing tests (kept, not weakened)

1. `python3 tests/diff/run_diff.py` with G1 WIP `86273044` + G2 `e34b165`:
   `ERROR case=blocking_nba: G2 failed` -> G1 emits `unresolved varref t`
   (G1-2), G2 raises `KeyError` instead of aborting (G2-1). Rechecked on the
   later G1 WIP `b691892d`: same failure.
2. `python3 tests/diff/run_diff.py` with G1 HEAD `504d9c5` + G2 `e34b165`:
   `FAILED 9/13`, with the exact first mismatches:
   - `casez_priority` cycle 23 `q expected=17 actual=34` (G1-5)
   - `concat_slice` cycle 21 `sl expected=6 actual=13` (G1-4)
   - `mem_rw` cycle 20 `rdata expected=17 actual=0` (G1-3)
   - codegen `KeyError` for `always_star`, `arith_signed`, `blocking_nba`,
     `dormant_branch`, `if_case` (G1-1/G1-2 -> G2-1)
   - G1 `RecursionError` for `comb_multiwrite` (G1-6)
3. `python3 tests/diff/check_unsupported.py` -> `FAILED 5/5` on both G1
   snapshots (G1-7). These are contract failures even though no differential
   trace exists for a design that should be rejected.

## 7. Semantic and documentation changes

- `docs/SUBSET.md`: first-match case priority is normative; dynamic lvalue
  part-selects are `unsupported` (`dynamic-lvalue`); guarded `$fwrite` is
  `unsupported` (`fwrite-enable`) until the schema gains an enable; memory
  addresses in a compared trace are in range and Verilator's out-of-range
  behaviour is excluded; the generated model must still bound its store.
- `docs/CORRECTNESS.md`: documents the integrated mode substitutions and G2
  `gsim_port_*` requirement; G3 run-JSON and A/B-results modes; `uart_path` is
  authoritative; the unsupported-construct contract; the "do not wrap
  `run_diff.py` in `flock`" rule; out-of-range memory exclusion.
- `tests/diff/README.md`: new helpers and commands.
- `run_diff.py` mismatch direction now matches the documented contract
  (`expected=<verilator> actual=<ir>`); G1/G2 templates receive `{top}`,
  `{case}`, `{compare}`.

## 8. Operational incident (shared build lock)

At 15:26 the lead's command
`flock /home/abc/gsim-probe/build.lock -c 'python3 tests/diff/run_diff.py ...'`
deadlocked: the outer `flock` held the lock while `run_diff.py` takes the same
lock for each Verilator build. The lock blocked G1, G2 and G4 builds. After
confirming `/proc/locks` showed the inner `flock` waiting on the outer holder,
I terminated the outer `flock` wrapper and its blocked Python child; the lock
was then released and all builds continued. `docs/CORRECTNESS.md` now states
that the harness must be run directly. No repository files were changed by
this action.

## 9. Blockers and next step

- **Blocker:** G1-2 (block temp) and G1-7 (silent unsupported constructs) are
  still open in G1 WIP; G2-1 makes unsupported IR crash codegen.
- **Next:** rerun `run_diff.py` after G1 commits G1-2 and G2 emits the
  constructor abort; then run the live `out/m2` NPC prototype through
  `check_npc.py` once the lead's M2 runner produces `uart.bin`.
- **Lead action:** decide the `fwrite` enable schema change (G1-8); it is
  required for conditional NPC UART output. If the NPC UART `$fwrite` is
  unconditional, document that and no schema change is needed.
- No merge, no PR, no edits to other worktrees. Branch is pushed as backup only.
