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
- Single clock named by `design.clock`; regs/memories update at end of a
  `step()` (NBA old-value semantics).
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

## 9. Work log

- 2026-12-05: program started; read paper notes, GSIM emitter/partition/reset
  code, NPC scripts, Verilator `--json-only`; schema frozen; agents launched.
