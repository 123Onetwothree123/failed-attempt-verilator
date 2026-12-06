# GSIM-style SV backend -- Stage 0 spike

Status: active. Owner: lead. Started: 2026-12-05.
Scope: 1-2 week timeboxed spike, not a backend product, not a PR.

## 1. Goal

Reuse the Verilator frontend, build an offline GSIM-style execution model, and
measure it on the Chisel NPC:

- baseline: Verilator `12.72 s` on the direct-NPC microbench, GSIM `2.53 s`
  (reported 5.03x, 1,744,054 cycles; G3 must reproduce or document the exact
  image/flags/cycle count).
- spike target: `>2x` over Verilator on the same image, same SimTop, both -O3,
  no trace/difftest.
- decision: `>2x` -> continue to opt-in backend integration; `1.2-2x` ->
  explain the gap (node/bit/codegen), continue only if closeable; `<1.2x` or
  correctness failure -> stop and write the conclusion.

The bounded-port path is closed (see `/home/abc/gsim-probe/GSIM-PERF-FINAL.md`,
`GSIM-PERF-MERGE-EVIDENCE.md`). GSIM wins through the full stack: supernode +
node-level + bit-level + codegen, not a single Verilator pass. This spike tests
the full stack offline before touching Verilator's default scheduling.

## 2. Strict scope

2-state, single clock, synthesizable subset only. No timing, DPI, 4-state,
async reset, multi-clock, MT. Spike boundary for public/IO/trace: only the
top-level ports needed by the NPC harness; no VPI/trace.

Pipeline:

1. Verilator frontend parses/elaborates/widths the Chisel-generated SV.
2. Graph extractor emits the minimal IR (`docs/IR.md`).
3. Execution-model generator:
   - per-node active bits, change propagation;
   - hard supernode contraction (outdeg=1, indeg=1, same-pred siblings) and
     topological DP, 20-50 ops/group, default 35;
   - 8-bit coarse active check;
   - C++ codegen.
4. Synthetic DAG differential tests (off/on), then NPC A/B.

## 3. IR interface

The interface is frozen in `docs/IR.md`. G1 must emit exactly that JSON; G2
must consume it. The lead owns schema changes. Any schema change requires a
version bump and a fixture update.

Key invariants:

- `ops` are topologically sorted and every arg id is smaller than the op id.
- Values are 2-state; unknown bits read as 0.
- Single clock named by `design.clock`; `step()` is pre-edge settle, NBA
  commit, post-edge settle. Outputs after `step()` are post-edge, matching a
  Verilator `clock=1` eval. `reg_next` / `mem_write` / `fwrite` buffers are
  persistent per op and consumed at the commit.
- A combinational variable has exactly one driver op; a register has exactly
  one `reg_next` op. Memories are explicit `mem_read` / `mem_write`.
- `dst` on an op names the variable it drives; `drivers` repeats this mapping
  for consumers that do not want to scan all ops.
- Unsupported constructs must be emitted as `op:"unsupported"` with a reason,
  never silently dropped.

## 4. Layout and ownership

Lead integration repo: `/home/abc/gsim-sv-proto` (this repo).

| Workstream | Directory | Branch | Owns |
|---|---|---|---|
| Lead | `/home/abc/gsim-sv-proto` | `main` | PROGRAM.md, docs/IR.md, fixtures, integration, final A/B |
| G1 graph | `/home/abc/gsim-sv-proto-g1` | `g1-graph` | `ir/` extractor/validator, synthetic SV cases, NPC IR |
| G2 exec | `/home/abc/gsim-sv-proto-g2` | `g2-exec` | `gen/` interpreter, grouper, C++ codegen, synthetic IR tests |
| G3 bench | `/home/abc/gsim-sv-proto-g3` | `g3-bench` | baseline reproduction, GSIM build, A/B runner |
| G4 semantics | `/home/abc/gsim-sv-proto-g4` | `g4-semantics` | subset spec, differential harness, correctness review |

Subagents never merge each other and never edit another workstream's files.
The lead merges into `main` and runs the integrated A/B.

## 5. Milestones

- M0: schema + fixture + synthetic SV; G1-G4 launched.
- M1: synthetic DAG off/on equivalence passes (interpreter vs generated C++,
  and both against Verilator on the same tiny SV). Timebox: 1 day.
- M2: NPC prototype runs, UART/checksum + halt PC + cycle count match
  Verilator. Timebox: 1-2 days after M1.
- M3: NPC A/B, same image and flags, `>2x` / `1.2-2x` / `<1.2x` decision.
  Timebox: 1-2 days.

Stop conditions:

- No M1 within 1 day -> report blocker, stop.
- NPC correctness cannot be established within 2 days after M1 -> stop.
- A/B `<1.2x` -> stop, write the measured conclusion.
- `free -g` available `<6 GB` or disk pressure -> stop the current build and
  report.

## 5.1 Spawning future workers (lead sessions)

Nested sessions do not expose the `subagent` tool. When this lead must create
a worker, use the OpenCode HTTP API; this creates a real child session whose
`parentID` is this session (not an independent `opencode run` process):

```sh
opencode api post /api/session \
  --data '{"parentID":"<lead-session>","agent":"general","title":"W1 ..."}'
opencode api post /api/session/<child>/move \
  --data '{"directory":"<worktree>"}'
opencode api post /api/session/<child>/prompt \
  --data '{"text":"<task>"}'
```

Do not use `opencode run` for workers. Do not create duplicate workers when a
sibling session already owns the worktree.

## 6. Resource discipline

- All builds `-j2`; serialize Verilator/GSIM/NPC/RTLMeter builds with
  `flock /home/abc/gsim-probe/build.lock`.
- Check `free -g` before builds; stop if available `<6 GB`.
- Put all builds/data under `/home`; do not use `/tmp` as a large workRoot.
  Clean old workRoots before new ones.
- No full regression. Only targeted tests.
- Do not change Verilator default paths, do not touch PR #9479, no PRs, no
  comments, no force-push.
- Zero logic comments in code. Only license headers, lint-required banners,
  and API documentation (`///` for public interfaces) are allowed.
- Each subagent pushes only its own WIP branch for backup. The lead integrates.

## 7. Reporting

Report only at milestones to the main agent. Each subagent writes `STATUS.md`
in its worktree with: current state, commands run, measured data, blockers,
next step, and whether it is done. Do not ask the user or the lead mid-flight.

## 8. Known baseline / references

- GSIM paper notes: `/home/abc/gsim-probe/PAPER-NOTES.md`
- Paper text: `/tmp/opencode/gsim.txt`
- GSIM source: `/home/abc/xiangshan-gsim-bench/gsim` commit `1267f2f`
- Bounded-port failure: `/home/abc/gsim-probe/GSIM-PERF-FINAL.md`,
  `GSIM-PERF-MERGE-EVIDENCE.md`
- NPC: `/home/abc/ysyx-workbench/npc`
- NPC generated SV: under
  `/home/abc/ysyx-workbench/npc/build/2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991/`
  (`riscv32e_npc_SimTop.sv`, 102k lines, top `riscv32e_npc_SimTop`).
- Verilator binary for extraction: `VERILATOR_ROOT=/home/abc/verilator
  /home/abc/verilator/bin/verilator_bin --json-only ...`
  (47 MB JSON, ~1 s, includes a `TYPETABLE` in `miscsp[0]` with widths).
- Verilator baseline binary:
  `/home/abc/ysyx-workbench/npc/build/239.../0fc.../ysyx_26030103_npc`
  run on `am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin`.
- GSIM host harness for NPC: `/home/abc/ysyx-workbench/npc/csrc/gsim/main.cpp`
  (UART chars from `uart_tx_valid`; reset 20 cycles; halt on `trap_valid`,
  halt code is GPR a0).

## 8.1 M2/M3 result (2026-12-05)

Stage 1 continues from this result; see `STAGE1-PROGRAM.md`.


- M2 correctness PASS: 513-byte UART, checksum `201d82f4a3363350`,
  halt PC `0x80003aa6`, 1,510,403 cycles; G4 checker MATCH.
- M3 A/B: Verilator 13.911 s, GSIM 3.161 s, prototype 24.844 s (0.56x).
  Prototype `.text` 2.07 MB, runtime RSS 137 MB.
- Profile: 5,168 groups, 437 active/cycle (8.4%), 12,690 ops/cycle (9.3%),
  19.17B op evaluations, ~805M op/s.
- Decision: 0.56x < 1.2x -> **stop** per Stage 0 criteria. Not a correctness
  failure; structural node-count/per-node cost failure. See
  `M2-M3-REPORT.md`.

## 9. Work log

- 2026-12-05: program started; read paper notes, GSIM emitter/partition/reset
  code, NPC scripts, Verilator `--json-only`; schema frozen; agents launched.
- 2026-12-05 execution-mode switch. Existing sessions:
  - G1 `ses_dbb0f2d81ffeor1LTA5vcALTod` -- interrupted; branch `g1-graph`
    HEAD `504d9c5` (WIP extractor committed/pushed).
  - G2 `ses_dbb0eb17affeM5qCPK6Ghw4pCe` -- interrupted; branch `g2-exec`
    HEAD `6f1383e` (WIP interp/group/codegen committed/pushed).
  - G3 `ses_dbb0ec00bffeFnQIEtfpJ0hC6v` -- succeeded; branch `g3-bench`
    HEAD `1d17938` (baseline + GSIM runner).
  - G4 `ses_dbb0e5531ffejWtfNkBTUycE8b` -- succeeded; branch `g4-semantics`
    HEAD `a7faaac` (subset + difftest + checker).
  - No new child sessions were created. The requested `subagent` tool is not
    exposed in this session: `tools.subagent` returns
    `Error: Unknown tool 'subagent'.` (also tried `tools.opencode.subagent`,
    `tools.session.subagent`, `tools["subagent"]` -- all unknown). We did not
    fall back to `opencode run`; no `opencode run` processes remain.
  - Lead-side working tree contains an untracked fallback extractor
    (`ir_fallback/`) and an integration copy of `gen/`; these are diagnostic
    aids, not agent deliverables.
- 2026-12-05 integration handoff. The main agent spawned G1-G4 as sibling
  sessions with `opencode-go/deepseek-v4.1-flash`; this session is the
  integrator and must not spawn or replace workers:
  - G1 `ses_dbaecb370ffeIV9Erv01nN0CwH` -- `g1-graph` @ `504d9c5`,
    continuing NPC IR.
  - G2 `ses_dbaec8d3fffeqYgjewC5YnTP1O` -- `g2-exec` @ `6f1383e`,
    continuing interp/codegen.
  - G3 `ses_dbaec6cb9ffeppRtvUG2FkQ6d7` -- `g3-bench` @ `1d17938`,
    baseline / A-B runner.
  - G4 `ses_dbaec4bceffe3tYB3i11916nee` -- `g4-semantics` @ `a7faaac`,
    NPC checker.
- 2026-12-05 G1 integration. Merged `g1-graph` @ `14a0f96` (`de81084`).
  `ir/tests/run_tests.py` 11/11 PASS (including blocking_nba/wide);
  full G1+G2+G4 `run_diff.py` 13/13 PASS; `check_unsupported.py` 5/5 PASS.
- 2026-12-05 fwrite-enable decision. v1 side-effect ops have no `enable`
  operand. Rather than a schema bump during M2, the NPC host `$fwrite` UART
  print is dropped from the NPC IR (`prune_ir.py --drop-side-effects`); the
  harness sets `uart_print_enable=0` and compares the `uart_tx_valid` /
  `uart_tx_data` pin stream, so the UART checksum is unaffected. Unconditional
  synthetic `fwrite`/`display` remain supported. A future v2 may add `enable`.
  This is recorded in `docs/IR.md` section 7.
- 2026-12-05 M1 integration. Merged `g2-exec` @ `e34b165` into master
  (`59da0b2`). Ran `python3 tests/run_all.py` on the integration tree:
  `RESULT PASS failures=0 fixtures=8`, including off/on cap 1 vs 35,
  dormant cap 1/8/35 hold 20/80, side effects, and the unsupported abort test.
  G2 still rejects widths >64; NPC has ~571 wide ops, so this is the M2
  blocker until G2 adds a wide path. G3/G4 are already integrated and green.

## 10. Flat spawn (2026-12-05)

The harness does not expose the `subagent` tool to nested sessions. The main
agent therefore spawned G1-G4 as sibling sessions, all with model
`opencode-go/deepseek-v4.1-flash`. The contractor remains the integrator and
must not spawn CLI workers or take over the workstreams.

| Workstream | Session | Branch / HEAD |
|---|---|---|
| G1 | `ses_dbaecb370ffeIV9Erv01nN0CwH` | `g1-graph` @ `504d9c5` |
| G2 | `ses_dbaec8d3fffeqYgjewC5YnTP1O` | `g2-exec` @ `6f1383e` |
| G3 | `ses_dbaec6cb9ffeppRtvUG2FkQ6d7` | `g3-bench` @ `1d17938` |
| G4 | `ses_dbaec4bceffe3tYB3i11916nee` | `g4-semantics` @ `a7faaac` |

The contractor integrates G1+G2 into `main`, runs the G3 A/B, and reports at
M1/M2/M3. If a worker fails or times out, the main agent respawns it; the
contractor does not implement the workstream itself.
