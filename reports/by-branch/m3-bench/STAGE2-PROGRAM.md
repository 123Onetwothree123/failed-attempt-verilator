# Stage 2: expression-tree IR (EIR) and fused codegen

Status: active. Owner: lead. Started: 2026-12-05.
Base code point: Stage 1 `f98969a` on `master` (docs on `5a29f9c`).
Scope: replace the flat primitive-op IR + per-op materialization with an
expression-tree IR where a node is a materialized value and its single-use cone
is an explicit expression tree. Fusion is the IR contract, not a codegen flag.

## 1. Why Stage 1 stopped

Stage 1 is bit-exact (UART 513 B, checksum `201d82f4a3363350`, halt PC
`0x80003aa6`, 1,510,403 cycles) but slow: 20.345 s versus Verilator 13.059 s
(0.64x) and GSIM 2.882 s (4.53x). The measured diagnosis:

- 98,475 flat primitive ops; 16,672 materialized values. GSIM's 10,246 nodes
  are *materialized values with expression trees*, so the comparable unit is
  M, not F.
- Codegen materializes every flat op as a local/field. A fused variant on the
  Stage 1 IR (`n3-codegen` `de6e791`) reduces emitted roots to 7,992 and
  inlines 77,211 values, but only reaches ~19.3 s. The remaining gap is per-op
  cost and active work, not just statement count.
- The fused variant still emits one `inline void GsimModel::gN(uint64_t& f)`
  per group and calls it from `settle()`. That is ~366 calls per simulated
  cycle, prevents cross-group optimization, and is a prime suspect for the
  ~1.3 ns/op (~4 host cycles/op) cost. GSIM emits all group bodies inline in a
  single `subStep` function.
- Activity is near its floor for a flat-op graph: A = 10,189 primitive
  ops/cycle (10.6% of static). Fusing single-use cones into nodes changes the
  activity granularity: a node changes less often than any intermediate op, so
  active *ops* should fall even if active nodes stay similar.

Stage 2 attacks exactly this: make the expression tree the IR contract, group
materialized nodes, and emit straight-line fused C++ inside one settle
function.

## 2. Gates and stop rule

Gate 1 (IR + boot):

- EIR `M <= 12,000` (target ~10,000), where M is nodes + sinks, excluding
  constants; report `M_comb`, `M_state`, `R`, `M_sink`.
- Fused codegen compiles and the **200k-cycle UART prefix** is byte-identical
  to Verilator's golden prefix (nonzero bytes; no need to reach the trap).
- `A <= 3,000` primitive ops/cycle and `C < 30,000` cross-group edges on the
  full NPC profile.

Gate 2 (the real gate):

- Full NPC prototype **>2x Verilator** (wall < ~6.95 s at the Stage 1 Verilator
  reference of 13.059 s), correctness bit-identical: UART 513 B sha
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0, 1,510,403
  cycles, 3 interleaved rounds on `taskset -c 2`.

Decision:

- `>2x`: freeze, 3-round A/B, report.
- `1.2-2x`: explain the gap with A, per-op cost, C, M and continue only if the
  remaining gap is closeable.
- `<1.2x` after the timebox: stop, write the measured conclusion.

Timebox: EIR schema+builder 1 day; codegen 1-2 days; A/B 1 day; 3-4 days total.

## 3. EIR contract (normative; full schema in `docs/EIR.md`)

The v1 IR stays the extractor output and the reference semantic model. EIR is a
derived layer. Every EIR must lower back to v1 exactly.

### 3.1 Shape

```json
{
  "format": "gsim-sv-eir", "version": 1,
  "design": "...", "clock": "clock", "reset": "reset",
  "reset_active_high": true,
  "vars": [ ... v1 vars unchanged ... ],
  "nodes": [ ... ],
  "sinks": [ ... ],
  "outputs": [ ... v1 var ids ... ],
  "stats": {}
}
```

`vars` and `outputs` are copied from v1. Node and sink ids are dense and
globally ordered by sink id after nodes (`sink.id >= len(nodes)` is not
required; ordering is by the `order` field, default array order).

### 3.2 Nodes

A node is a materialized value. Kinds:

| kind | `var` | `expr` | meaning |
|---|---|---|---|
| `input` | top input var | null | current input value |
| `reg` | reg var | next-state tree | register; reading the node gives the current state, `expr` is the value committed at the edge |
| `comb` | driven wire/output var or null | value tree | combinational value; if `var` is set it is the unique driver of that var |
| `mem_read` | null | address tree | combinational `mem[addr]`; `mem` names the memory var |

Fields: `id`, `kind`, `width`, `signed`, `var`, `mem`, `expr`, `loc`.
`width`/`signed` equal the corresponding v1 op result for `comb`/`mem_read`,
the var width for `input`/`reg`. `mem_read.width` is the element width and
`expr` is the address.

Every reg has exactly one `reg` node (its `reg_next`); every input has exactly
one `input` node; repeated reads of the same reg/input share the node. Every
`mem_read` in v1 becomes a `mem_read` node (do not deduplicate across different
address expressions initially; E3 may CSE).

### 3.3 Expression trees

A tree is one of:

```json
{"node": 12}
{"const": "255", "width": 8, "signed": false}
{"op": "add", "width": 8, "signed": false, "args": [tree, tree]}
{"op": "slice", "width": 4, "signed": false, "args": [tree], "lsb": 2}
{"op": "replicate", "width": 16, "signed": false, "args": [tree], "count": 2}
```

`op` is any v1 pure op (`not neg and or xor add sub mul div mod shl shr sar eq
ne lt le gt ge logand logor lognot redand redor redxor mux concat slice sext
zext replicate`). `args` are trees. `concat` takes N args MSB-first. Widths and
signedness are exactly the v1 semantics (modulo 2^width, 2-state).

Leaves:

- `{"node": id}` reads a materialized value. For `input`/`reg` nodes this is a
  state read (current input / current register), always available.
- `{"const": ...}` is a literal and never activates anything.

### 3.4 Sinks

```json
{"id": 90001, "kind": "mem_write", "mem": 6,
 "addr": tree, "data": tree, "enable": tree}
{"id": 90002, "kind": "fwrite", "fd": 2, "format": "...", "args": [tree]}
{"id": 90003, "kind": "display", "format": "...", "args": [tree]}
{"id": 90004, "kind": "finish"}
{"id": 90005, "kind": "unsupported", "reason": "..."}
```

Sinks are evaluated when their group is active, writing the same persistent
per-sink buffers as v1. Commit applies `mem_write` buffers and emits
`fwrite`/`display` buffers in sink order, exactly as v1 does in op-id order.
`finish` and `unsupported` keep v1 behavior. Sinks are group members for
activity/ordering.

### 3.5 Fusion and materialization rules

Every v1 op is represented exactly once:

- `const` becomes a const leaf (no node).
- `var` becomes a reference to the shared `input`/`reg` node.
- `reg_next` becomes the `expr` of its `reg` node.
- `mem_read` becomes a `mem_read` node.
- `mem_write`/`fwrite`/`display`/`finish`/`unsupported` become sinks.
- every other pure op is either the root of a node or an internal tree op.

Materialize a pure op as a node when any of:

- it is the root of a `comb` node that drives a top output (harness-visible),
- fanout > 1 and the inline cost model says extraction is cheaper,
- extraction is required to bound tree size (`--max-expr-ops`, default 64) or
  to break a long chain,
- it is explicitly requested by `--extract` for experiments.

Otherwise fuse it into its single consumer's tree. Inlining a fanout > 1 value
is allowed when the cost model says recomputation is cheaper; each use copies
the tree and the materialized node disappears. The builder must be
deterministic and record the policy and resulting counts in `stats`.

Fusion is independent of grouping: **a node's expression tree is indivisible
for scheduling and grouping.** Grouping operates on nodes and sinks only.

### 3.6 Ordering and semantics

Node ids are topological for value dependencies: a `comb`/`mem_read` node's
tree may reference only `input`/`reg` nodes or `comb`/`mem_read` nodes with a
smaller id. A `reg` node's next-state tree may reference any `input`/`reg`
node (state read, including itself) but only smaller `comb`/`mem_read` nodes.
Sinks follow the same rule.

At construction all state is zero and all groups are active. `step()` keeps the
v1 three phases:

1. Pre-edge settle: evaluate active groups in topological group order; clear
   the group's active bit before evaluating it; evaluate member nodes/sinks in
   id order.
2. Commit: apply reg next buffers in reg-node order; if a register changed,
   activate the groups of every node/sink that directly references that reg
   node. Apply memory writes in sink order; activate every `mem_read` node of
   the written memory. Emit side-effect buffers in sink order.
3. Post-edge settle: evaluate the groups activated by commit.

Evaluating a node computes its tree. If the node is a group local, the value
stays in a C++ local. Otherwise the new value is written to a field, compared
with the old value, and if different the groups of its direct consumers are
activated. `input` nodes have no computation; input changes activate the
groups of their direct consumers. `reg` nodes compute the next-state buffer
and mark the register dirty; they do not change the current value until commit.
`mem_read` nodes re-read memory. Sink evaluation writes the persistent sink
buffer; commit emits it.

This is equivalent to v1 because every fused op is single-use (or safely
recomputed), so no intermediate value is observable except through the node
that owns the tree.

## 4. Workstreams

Each worker owns its branch and worktree. Do not edit another workstream's
files. Write `STATUS.md` with state, commands, measurements, blockers and next
step. Commit and push WIP regularly for backup; never force-push.

### E1 `e1-eir` -- `/home/abc/gsim-sv-proto-s2e1`

Owns `gen/eir/__init__.py`, `gen/eir/schema.py`, `gen/eir/build.py`,
`gen/eir/flatten.py`, `gen/eir/census.py`, `docs/EIR.md`, `tests/eir/`.

1. Freeze `docs/EIR.md` from section 3; add precise JSON schema and validator
   rules. Commit this first and write `STATUS.md` so E2/E3 can start.
2. Build `schema.py` (load/save/validate, tree walkers, topological checks)
   and `build.py` (v1 -> EIR) with:
   - shared input/reg nodes, mem_read nodes, reg nodes, sinks;
   - single-use fusion, top-output roots, CSE/alias reuse from the v1 IR;
   - inline cost model with `--policy {none,cheap,cost}` and
     `--max-expr-ops`; report M/F/A-shape for each policy;
   - deterministic node ids and a stable JSON serialization.
3. Build `flatten.py` (EIR -> v1) and `census.py` (F, M, M_comb, M_state, R,
   M_sink, tree-size histogram, fanout histogram, C with a temporary
   identity/contiguous grouping).
4. Produce `out/eir/npc.eir.json` from
   `/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json`. Record exact commands
   and the before/after table in `STATUS.md`.
5. Equivalence: for every `tests/fixtures/*.ir.json`, build EIR, flatten back
   to v1, and compare `gen/interp.py` traces cycle-by-cycle against the
   original. Also run a 2,000-cycle NPC prefix trace comparison if feasible.
   Any mismatch is a hard failure; never weaken the check.
6. Validate EIR invariants: dense ids, topological value deps, no cycles,
   every v1 op accounted for exactly once, `drivers`/`outputs` preserved.
7. Hand-off artifacts: `out/eir/npc.eir.json`, `out/eir/census.json`,
   `out/eir/fixtures/*.eir.json`, `tests/eir/run_tests.py` green.

### E2 `e2-codegen` -- `/home/abc/gsim-sv-proto-s2e2`

Owns `gen/eir/codegen.py`, `gen/eir/rt/*`, `tests/eir_codegen/`.

Start from E1's `docs/EIR.md` and fixture EIRs; do not wait for the full NPC
EIR to write the emitter.

1. Emit the same public ABI as `gen/codegen.py`: `GsimModel` with `step()`,
   `cycle()`, `finished()`, port accessors and `gsim_port_*` helpers, so
   `bench/npc_main.cpp` and G4 drivers work unchanged.
2. Emit settle as a **small number of large functions with all group bodies
   inline** (GSIM `subStep` style), not one function per group. Use 8-bit
   coarse active words first (validated); a 64-bit/ctz variant is allowed only
   after the 8-bit version boots. Initialize every active word bit correctly.
3. For each node: emit one straight-line C++ expression. Single-use nodes in
   the same group may be substituted into the consumer expression; shared or
   cross-group values become fields. A field update is
   `new = expr; if (new != field) { field = new; activate...; }`. Group locals
   declared once per group. Lazy `mux` (branch form for expensive arms) and
   measure the generated assembly for cmov versus branch.
4. Per-value width specialization: <=64 `uint64_t`, <=128 `unsigned __int128`,
   >128 exact-lane wide type. No global 16-lane type.
5. Reg next buffers + dirty commit: only commit registers whose reg node was
   evaluated; keep memory/side-effect commit exactly v1.
6. `--profile` counters must count primitive ops in evaluated expression trees
   (so A is comparable to Stage 1) plus groups checked/active.
7. CLI:
   `python3 -m gen.eir.codegen --eir <eir> --groups <groups.json|auto>
    --cap N --out <dir> [--profile] [--policy ...]`.
   `--groups auto` uses E3's grouper when present, else a contiguous fallback.
8. Validate first on fixtures, then the 200k NPC prefix, then the full image.
   Record `.text`, model size, compile time, A, C, G.
9. Reference implementation to review (not merge): `n3-codegen` `de6e791`
   fusion/dirty/8-bit code. Reimplement on EIR; do not copy its per-group
   function shape.

### E3 `e3-opt` -- `/home/abc/gsim-sv-proto-s2e3`

Owns `gen/eir/opt.py`, `gen/eir/group.py`, `tests/eir_opt/`.

Start after E1's first frozen EIR. Do not edit `schema.py`, `build.py`,
`codegen.py`.

1. EIR passes: constant folding inside trees, algebraic identities, slice/
   zext/mux canonicalization, CSE of identical trees/nodes, DCE, inline/extract
   re-cutting using a measured cost model. Every pass must preserve flatten
   equivalence (use E1's `flatten.py` + `gen/interp.py`).
2. Grouping over nodes/sinks: hard contraction (outdeg=1, indeg=1, same-pred
   siblings) respecting a cap, topological order, prefix DP with real cut-edge
   cost plus a per-group check term and an activity-amplification term, then a
   boundary refinement. Cap in nodes (default 35) and/or ops; measure
   {8,16,24,35,48} and report A/wall/C/`.text`.
3. Target `A <= 3,000` and `C < 30,000`. If a smaller active cone requires
   smaller groups, quantify the check cost; do not tune blindly.
4. Output `out/eir/npc.groups.json` with `node group` and `sink group`, plus
   stats. E2 consumes it.
5. Keep the representative patterns from N2 (one-hot, eq(concat/const),
   shift+slice) only if they fire and preserve equivalence; `bits` narrow
   remains experimental and must not be merged without a booting NPC.

### E4 `e4-bench` -- `/home/abc/gsim-sv-proto-s2e4`

Owns `bench/stage2.py`, `bench/stage2_check.py`, `bench/stage2_compare.py`,
`bench/results/stage2/`.

1. Bring `bench/stage1.py`, `stage1_check.py`, `stage1_compare.py` from
   `n4-bench` (merge or copy; do not edit Stage 1's worktree) and add:
   - `--eir`, `--groups`, `--cap`, `--codegen-module gen.eir.codegen`;
   - `--prefix-cycles 200000` mode: run `npc <image> 200000 --uart-out`,
     compare the byte stream as a prefix of the golden UART, require nonzero
     bytes and no mismatch; a timeout exit is expected and not a failure in
     prefix mode;
   - full mode: all Stage 1 golden checks, full 3-round interleaved A/B.
2. Compile with `g++ -O3 -std=c++17 -I <model> <model>/model.cpp
   bench/npc_main.cpp` under `flock /home/abc/gsim-probe/build.lock`.
   One NPC/compile job at a time. 300 s run timeout; kill the process tree.
3. Report wall, cycles, UART sha/bytes, checksum, halt PC/code, `.text`, model
   source size, max RSS, M/F/C/A/G, and the golden comparison. Preserve the
   first mismatch. Never shorten the image or weaken a check.
4. Establish a Stage 1 reference result in `out/stage2/base/` (reuse the frozen
   Stage 1 candidate) so E2/E3 candidates have a same-host comparison.
5. Gate every candidate: fixtures -> 200k prefix -> full image -> 3-round A/B
   only for a frozen candidate.

## 5. Integration protocol

- Lead worktree `/home/abc/gsim-sv-proto-s2lead`, branch `s2-lead`, from
  `5a29f9c` (code identical to `f98969a`).
- Shared read-only inputs:
  - `/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json` (N1 IR),
  - `/home/abc/gsim-sv-proto/out/m2/npc.ir.json` (raw M2),
  - golden values from `bench/stage1.py`.
- Worker artifacts stay in their worktree `out/`. E2/E3 read E1's artifacts by
  absolute path; the lead copies the winning pipeline into `s2-lead`.
- Merge order: E1 (schema/build/flatten/census) -> E2 (codegen) -> E3
  (optimizer/grouping) -> E4 harness. At each merge the lead runs E1's
  equivalence tests, E2 fixture boots, and the 200k prefix.
- Final pipeline (lead-owned, reproducible):

  ```sh
  python3 -m gen.eir.build \
      --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
      --out out/eir/npc.eir.json --policy cost
  python3 -m gen.eir.opt --eir out/eir/npc.eir.json \
      --out out/eir/npc.opt.eir.json
  python3 -m gen.eir.group --eir out/eir/npc.opt.eir.json \
      --out out/eir/npc.groups.json --cap 35
  python3 -m gen.eir.codegen --eir out/eir/npc.opt.eir.json \
      --groups out/eir/npc.groups.json --out out/eir/model --profile
  g++ -O3 -std=c++17 -I out/eir/model out/eir/model/model.cpp \
      bench/npc_main.cpp -o out/eir/npc
  ```

  The exact pass order and policy used for the final result must be written in
  `STAGE2-REPORT.md`.

## 6. Resource and safety rules

- Builds `-j2`; serialize codegen/compile/NPC runs with
  `flock /home/abc/gsim-probe/build.lock`; one NPC/RTLMeter run at a time.
- Check `free -g` before a build; stop if available < 6 GB.
- All work under `/home`; no large `/tmp` workRoot. Clean old workRoots.
- Do not change Verilator defaults, do not touch PR #9479, no PR/comment,
  no force-push.
- Do not modify the Stage 1 worktrees or branches; they are evidence.
- Zero logic comments in code; only license headers, lint banners and public
  API docs (`///`).

## 7. Reporting

Workers write `STATUS.md` and commit. The lead reads at milestones and reports
to the main agent only at Gate 1 and Gate 2. Do not ask the user mid-flight.
