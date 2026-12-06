# EIR: Expression-tree Intermediate Representation, version 1 (Stage 2)

Status: frozen interface for Stage 2. Owner: lead. Derived from v1
(`docs/IR.md`); v1 remains the extractor output and the reference semantics.

EIR makes fusion the IR contract: a **node** is a materialized value and its
single-use primitive cone is an explicit **expression tree**. Repeated reads of
a register or input share one state node. Grouping and scheduling operate on
nodes, never on individual tree ops, so an expression tree is indivisible.

## 1. File shape

```json
{
  "format": "gsim-sv-eir",
  "version": 1,
  "design": "riscv32e_npc_SimTop",
  "clock": "clock",
  "reset": "reset",
  "reset_active_high": true,
  "vars": [],
  "nodes": [],
  "sinks": [],
  "outputs": [],
  "stats": {}
}
```

- `vars` and `outputs` are copied verbatim from the v1 IR. Var ids are v1 var
  ids. `clock`/`reset` name top input vars.
- Node ids are dense integers starting at 0. Sink ids have their own dense
  namespace starting at 0. Sinks are ordered by array order; the encoder must
  preserve v1 op order for commit and side-effect emission.
- `nodes` are ordered topologically for value dependencies (section 4).
- `stats` is descriptive only and must not affect semantics.

## 2. Nodes

```json
{"id": 12, "kind": "comb", "width": 8, "signed": false,
 "var": 40, "mem": null, "expr": {"op": "add", "width": 8, "args": [...]},
 "loc": "top.sv:10"}
```

| field | meaning |
|---|---|
| `id` | dense node id |
| `kind` | `input`, `reg`, `comb`, or `mem_read` |
| `width` | result width for `comb`/`mem_read`; declared width for `input`/`reg` |
| `signed` | result/declared signedness |
| `var` | `input`/`reg`: source var id; `comb`/`mem_read`: driven var id if it drives a v1 var, else null |
| `mem` | `mem_read` only: memory var id |
| `expr` | `input`: null; `reg`: next-state tree; `comb`: value tree; `mem_read`: address tree |
| `loc` | optional debug location string |

Rules:

- Every v1 top input and every v1 reg has exactly one node (`input`/`reg`).
  Multiple v1 `var` ops reading the same input/reg map to that node. A
  `comb` node's `var` is the unique driver var when the v1 op had `dst`; it is
  required when the var is a top output, otherwise advisory.
- Every v1 `reg_next` becomes the `expr` of its reg node. There is no separate
  `reg_next` record. A reg node's `expr` is never null.
- Every v1 `mem_read` becomes a `mem_read` node. `width` is the element width;
  `expr` is the address tree. Two mem_reads with different addresses are
  distinct nodes; CSE may merge identical trees.
- Memory vars themselves are not nodes; they appear only in `mem_read.mem` and
  `mem_write.mem`.
- A node value must be observable: `comb` nodes exist for top outputs,
  shared/fanout values chosen by the cost model, and extraction cuts. A
  single-use pure op that is not a root is fused into its consumer's tree.

## 3. Expression trees

A tree is one of:

```json
{"node": 12}
{"const": "255", "width": 8, "signed": false}
{"op": "add", "width": 8, "signed": false, "args": [tree, tree]}
{"op": "slice", "width": 4, "signed": false, "args": [tree], "lsb": 2}
{"op": "replicate", "width": 16, "signed": false, "args": [tree], "count": 2}
```

- `{"node": id}` reads a materialized node's value in the current evaluation
  (for `reg`/`input` this is the current state; a reg's own next-state tree may
  read the reg itself).
- `{"const": "<decimal>", ...}` is a constant. Constants never activate and are
  not nodes.
- `{"op": ...}` is any v1 pure op: `not neg and or xor add sub mul div mod
  shl shr sar eq ne lt le gt ge logand logor lognot redand redor redxor mux
  concat slice sext zext replicate`. `args` are trees. Some ops carry `lsb`
  (`slice`) or `count` (`replicate`); `concat` takes N args MSB-first.
- `width` and `signed` follow v1 exactly. Arithmetic is two's complement
  modulo 2^width; values are 2-state (unknown bits read 0).
- Tree size/depth is bounded by the builder (`--max-expr-ops`, default 64) by
  extracting a subtree as a new `comb` node.

All v1 ops delegated to trees (`and`, `or`, `xor`, `add`, `sub`, `mul`, `div`,
`mod`, `shl`, `shr`, `sar`, `eq`, `ne`, `lt`, `le`, `gt`, `ge`, `logand`,
`logor`, `lognot`, `redand`, `redor`, `redxor`, `mux`, `concat`, `slice`,
`sext`, `zext`, `replicate`, `not`, `neg`) are legal tree ops.

## 4. Ordering and validity

- A `comb` or `mem_read` node's tree may reference only `input`/`reg` nodes or
  `comb`/`mem_read` nodes with a strictly smaller id.
- A `reg` node's next-state tree may reference any `input`/`reg` node
  (including itself) and only smaller `comb`/`mem_read` nodes.
- A sink's trees follow the `comb`/`mem_read` rule.
- There must be no dependency cycle among `comb`/`mem_read` nodes. State reads
  do not create ordering edges.
- `var` ids in nodes/sinks must exist in `vars`; kinds must agree
  (`input` node -> `kind:"input"`, `reg` node -> `kind:"reg"`,
  `mem_read.mem` -> `kind:"mem"`).
- Every v1 pure/source/sink op is represented exactly once. The validator
  checks this by construction counts recorded in `stats` and by re-lowering.

## 5. Sinks

```json
{"id": 0, "kind": "mem_write", "mem": 6,
 "addr": tree, "data": tree, "enable": tree}
{"id": 1, "kind": "fwrite", "fd": 2, "format": "...", "args": [tree]}
{"id": 2, "kind": "display", "format": "...", "args": [tree]}
{"id": 3, "kind": "finish"}
{"id": 4, "kind": "unsupported", "reason": "..."}
```

Sinks are evaluated when their group is active, writing the persistent per-sink
buffers. Commit applies `mem_write` buffers in sink order (address, data,
enable non-none), activates every `mem_read` node of the written memory, and
emits `fwrite`/`display` buffers in sink order. `finish` sets the finish flag.
`unsupported` makes construction abort with the v1 reason. Sinks are group
members with the same activity/ordering rules as nodes.

## 6. Groups (derived artifact)

Grouping is not part of the EIR file. `gen/eir/group.py` produces:

```json
{"format": "gsim-sv-eir-groups", "version": 1,
 "cap": 35,
 "node_group": [gid_for_node_0, ...],
 "sink_group": [gid_for_sink_0, ...],
 "groups": [{"id": 0, "nodes": [...], "sinks": [...]}, ...],
 "stats": {"groups": 0, "cut_edges": 0, "max_ops": 0}}
```

Groups are topologically ordered: for every value dependency from group `a` to
group `b`, `a <= b` (a node may be in the same group as its consumer; the node
id order defines evaluation order within the group). A group's active bit is
set when a producer in an earlier group changes; same-group consumers need no
activation.

`input` nodes are always-available leaves and MUST NOT be group members; input
changes activate the groups of their direct consumers. `node_group` may still
assign them a group id for convenience, but group member lists exclude them. `reg` nodes are group
members because their next-state trees must be evaluated. A `mem_read` node is
a group member; memory-write commit activates all `mem_read` groups of that
memory.

## 7. Execution semantics (normative)

Construction: all state zero; all groups active.

`step()` has the v1 three phases:

1. **Pre-edge settle.** For each active group in topological order, clear its
   active bit and evaluate its member nodes and sinks in id order.
2. **Commit.** Apply reg next buffers in reg-node order; if a register's value
   changes, activate every group that contains a node/sink with a direct
   `{"node": reg_id}` leaf. Apply memory writes in sink order; activate every
   `mem_read` node of the written memory. Emit side-effect buffers in sink
   order. Committing every reg every cycle is the reference behavior; a dirty
   list that commits only evaluated reg nodes is allowed only after it is
   proven cycle-identical on the full image, because v1 applies persistent reg
   next buffers every step.
3. **Post-edge settle.** Evaluate groups activated by commit.

Node evaluation:

- `input`: no computation; the value is the input field.
- `comb`: compute the value tree from current node/input/reg values and memory.
- `mem_read`: compute the address tree, then read memory.
- `reg`: compute the next-state tree into the persistent reg-next buffer and
  mark the register dirty. The current reg value does not change until commit.
- Sink: compute its trees and write the persistent buffer.

A node's value is a group-local C++ value when all its consumers are in the
same group; otherwise it is a field. A field update compares new and old and
activates the groups of direct consumers only when the value changed. Group
locals need no compare. Input changes activate the groups of direct consumers.
Reg commit activation uses the direct `{"node": reg_id}` leaves after fusion
(an inlined expression reads the reg leaf directly).

This is semantically identical to v1: every fused op is single-use, so no
intermediate value is observable except through its owning node.

## 8. Lowering back to v1

`gen/eir/flatten.py` reconstructs a valid v1 IR:

- one `input`/`reg` `var` op per state node, reused by all references;
- one `comb` value op per `comb` node, with `dst = node.var` when set;
- one `mem_read` op per `mem_read` node;
- one `reg_next` op per reg node;
- one sink op per sink;
- tree ops emitted in postorder before their consumer.

The flattened IR must pass `ir/validate.py` and `gen/opt/util.validate`, and
`gen/interp.py` must produce cycle-identical traces to the original v1 IR on
every fixture and on the NPC prefix. This is the Stage 2 equivalence contract.

## 9. Counts

- `F`: primitive ops represented by all trees plus sink trees (v1-equivalent
  flat op count, excluding const leaves).
- `M`: `len(nodes) + len(sinks)`.
- `M_comb`: `comb` + `mem_read` nodes.
- `M_state`: `input` + `reg` nodes.
- `R`: number of `reg` nodes (next-state roots).
- `M_sink`: number of sinks.
- `C`: number of dependencies `producer comb/mem_read node -> consumer
  node/sink` whose groups differ. State-read activation edges are reported
  separately as `C_state`.
- `A`: profile primitive ops evaluated per cycle (each evaluated node counts
  its tree ops; each evaluated sink counts its trees).
- `G`: profile groups checked / active per cycle.

## 10. Builder details (`gen/eir/build.py`)

This section records implementation choices; it does not change sections 1-9.

### 10.1 Driver authority

The v1 `drivers` list is the authority for variable drivers. It is not always
true that `driver.var == op.dst`: the N1 NPC IR drives four top outputs from
ops without a `dst` (three `var` reads and one `slice`). The builder therefore
builds `driver_of_var`, `driver_vars_of_op`, and forces every pure op that
drives a top output. A `comb`/`mem_read` node takes its `var` from the driver
map, preferring `op.dst` when the op drives several variables.

Top-output drivers that do not produce a value node get a comb alias node:

- a `var` driver becomes `{"kind": "comb", "var": <output>, "expr":
  {"node": <state node>}}`;
- a `const` driver becomes a comb node with a const leaf;
- a pure/`mem_read` driver reuses its normal node when that node already carries
  the output var, otherwise an alias comb node `{"node": <driver node>}` is
  appended after all op roots.

Aliases depend only on existing nodes, so appending them after the op roots
keeps node ids topological. The alias count is `stats.synthetic_outputs`.

### 10.2 Materialization policies

For a pure op `v` let `uses(v)` be its reference count (including `fmt_args`,
`enable`, and `reg_next` operands) and `size(v)` be the op count of its fully
fused cone with the current materialization decisions (materialized children
contribute one leaf and zero op count).

- `none`: materialize every pure op with `uses(v) > 1`; single-use ops fuse.
- `cheap`: as `none`, but inline a multi-use op when `uses(v) <= 3`,
  `size(v) <= 2`, and the op is in the builder's cheap-op set.
- `cost`: inline a multi-use op when `uses(v) <= 8` and
  `(uses(v) - 1) * size(v) <= 6` (defaults; the budget is recorded in
  `stats.params`).

Dead pure ops (`uses == 0`) are materialized so every v1 op is accounted for.
`--extract` forces additional pure ops to become nodes.

`--max-expr-ops` (default 64) is enforced while fusing: whenever a cone's op
count would exceed the cap, the largest inlined direct child cone is promoted
to a node (ties broken by smaller op id) until the cap holds. Promotions are
recorded as `stats.cap_promoted` and are deterministic. Node ids are assigned
after all decisions: input nodes first in var-id order, then roots in v1 op-id
order, then output aliases in `(driver op id, var id)` order.

### 10.3 Accounting

`stats.accounting` counts every v1 op exactly once as `const`, `var`,
`reg_next`, `mem_read`, `sink`, `pure_node`, or `pure_inline`.
`stats.represented_ops` equals `stats.v1_ops`; `stats.F` is the number of
primitive op instances in all trees, and
`stats.extra_inline_instances = F - v1_pure_ops` is the number of recomputed
instances created by multi-use inlining.

## 11. Flatten details (`gen/eir/flatten.py`)

- One `var` op is emitted for every `input`/`reg` node (shared by all tree
  leaves that read it).
- Tree ops are emitted in postorder before the consuming op; const leaves are
  deduplicated by `(value, width, signed)`.
- A comb node whose expression is a bare leaf is lowered through a same-width
  `zext` identity op so the node's driver var is still driven.
- `sext` is emitted with `"signed": true`; v1 fixtures omit the field while the
  semantics sign-extend by op name, and the v1 validator requires the flag.
- Wire variables whose driver was fused away are dropped from the lowered
  `vars`; top output variables are always driven by a node or alias, so they
  are preserved. Variables are renumbered densely and `outputs` is remapped.
- The lowered document carries the `stats` fields required by
  `ir/validate.py` (`n_vars`, `n_ops`, `n_regs`, `n_mems`, `op_hist`,
  `max_width`).

## 12. Census details (`gen/eir/census.py`)

`F`, `M`, `M_comb`, `M_state`, `R`, `M_sink`, tree size/depth histograms, node
fanout histograms, and width histograms follow section 9. `C` counts every
`{"node": comb_or_mem_read}` leaf whose consumer's group differs; `C_state`
does the same for register leaves; `C_input` counts input leaves and is not a
group edge because input nodes are not group members. The fallback grouping
is deterministic: input nodes are excluded, and the remaining nodes in id order
followed by sinks in id order are packed contiguously into groups of `cap`
members. `--groups-out` writes the group artifact shape of section 6.
