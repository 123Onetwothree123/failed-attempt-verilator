# P13: Chisel/FIRRTL to Verilator AST front-end census

Read-only measurement of the same NPC design through four representations:

```
Chisel --firtool--> FIRRTL .fir --GSIM--> primitive graph  (gsim_topo, gsim_final)
Chisel --firtool--> Verilog SV --Verilator--> AST        (ast)
                              AST --extract--> v1 IR      (v1ir, v1pruned)
                              v1 IR --fuse--> EIR         (eir)
```

All numbers below are from the artifacts listed in "Reproduce". No product
code was changed.

## TL;DR

1. **GSIM can dump the graph.** `--dump --dump-json --dump-stages=TopoSort
   --dump-assign-tree` produced a 125 MB JSON with nodes, edges, per-node
   assign trees, ops, widths and signs. `TopoSort` is the first stage that
   contains *all* nodes; the `Init` dump only contains source supernodes and is
   unusable for an op census.
2. **Total primitive-op count is not inflated by Chisel to Verilog.** Raw
   FIRRTL has 92,268 data ops; the Verilator AST has 102,554 (+11.1%). After
   our existing DCE/pruning the extracted v1 IR has 92,418 (+0.2%). The two
   netlists are essentially the same size.
3. **The op mix is distorted, not the op count.** Pruned v1 vs FIRRTL:
   `eq` x2.21, `mux+when` x1.39, `zext/sext` x24.2, `slice` x0.39.
   The extra `eq`/`mux` is Verilog `case` lowering (64% of pruned muxes have an
   `eq`-against-constant select); the extra `extend` is Verilator making widths
   explicit where FIRRTL keeps them implicit. These cancel in the total.
4. **EIR does not shrink the op population; it repackages it.** EIR represents
   the same 92,418 unique pure ops but emits 126,536 inline instances (+36.9%)
   and only 9,318 materialized nodes. 81.3% of the extra instances are
   duplicated `mux` and `eq` ops (12,854 + 14,888).
5. **Cone support is inflated by field/register granularity, not by logic.**
   Pruned v1 cones have 2.57x more support *names* but only 1.90x more support
   *bits* than FIRRTL; the design has 2.37x more register variables (2,707 vs
   1,142). 125 split vector registers alone account for 977 v1 registers.
6. **`_GEN_*` is a naming artifact, not a pass target.** 1,405 `_GEN_` wire
   variables remain after pruning, but zero are read by a `var` op (wires are
   inlined) and FIRRTL has no `_GEN_` name at all. There is no dedicated mux
   population to merge.

**Bottom line:** front-end op-count distortion is about **+11% at the AST
level and +0.2% after DCE**; composition distortion is large but
representational. The measurable EIR inflation (+37%) comes from the fusion
policy duplicating case-decode mux/eq logic, not from Chisel.

## Data sources

| Role | File | Note |
|---|---|---|
| FIRRTL | `/home/abc/npc-gsim-bench/npc/build/0650.../6238.../riscv32e_npc_SimTop.fir` | 24 MB, 4,048 single-instance modules |
| GSIM binary | `/home/abc/xiangshan-gsim-bench/gsim/build/gsim/gsim` | `master-2026-12-01-1267f2f-dirty` |
| GSIM TopoSort | `/home/abc/p13/gsim_topo/riscv32e_npc_SimTop_0TopoSort.json` | 125 MB, pre-optimization |
| GSIM Final | `/home/abc/p13/gsim_final/riscv32e_npc_SimTop_0Final.json` | 54 MB, post-optimization |
| Verilator AST | `/home/abc/gsim-sv-proto/ir/tmp/objflat/Vriscv32e_npc_SimTop.tree.json` | 128 MB, `$root` only (flattened) |
| v1 raw | `/home/abc/gsim-sv-proto/out/npc.ir.json` | 163,621 ops |
| v1 pruned | `/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json` | 98,475 ops; **this is EIR's input** |
| EIR | `/home/abc/gsim-sv-proto/out/eir/npc.eir.json` | 9,318 nodes, 6 sinks |
| EIR groups | `/home/abc/gsim-sv-proto/out/eir/npc.groups.g192.json` | 795 groups, cap 192 |

Tool versions: Verilator 5.055 devel, GSIM master-2026-12-01, clang 23.1.5.

Caveat found during the census: GSIM ties `debug_commit`,
`debug_access_fault*` to constant 0 at TopoSort while v1 exposes internal
`cpu.io_debug_*_REG` registers. The two netlists are therefore not
output-equivalent on all debug ports. Op and cone statistics are still valid;
per-output cone joins are not.

## Graph size

| Stage | Graph nodes | Edges | Primitive data ops | Computation | Structural | Local tree / RHS mean |
|---|---:|---:|---:|---:|---:|---:|
| GSIM TopoSort | 144,178 | 183,568 | **92,268** | 47,844 | 42,172 | 3.33 |
| GSIM Final | 48,063 | 78,757 | 43,715 | 24,797 | 17,262 | 4.08 |
| Verilator AST | 597,209 AST nodes | - | **102,554** | 54,132 | 48,422 | 3.42 |
| v1 IR raw | 163,621 ops | - | **157,482** | 110,284 | 47,198 | - |
| v1 IR pruned | 98,475 ops | - | **92,418** | 63,475 | 28,943 | - |
| EIR | 9,318 nodes | - | **126,536** instances | 95,750 | 30,786 | 13.57 |

"Data ops" = arithmetic + compare + bitwise + reduce + shift + mux/when +
slice/index + concat + extend + replicate; leaves (const/var/reg) and memory
sinks are excluded. GSIM "when" is counted with mux. AST "local RHS mean" is
per assignment RHS; EIR is per materialized expression tree (cap 64).

Key ratios:

| Ratio | Value |
|---|---:|
| AST data ops / GSIM TopoSort | **1.111** |
| v1 raw / GSIM TopoSort | 1.707 |
| v1 pruned / GSIM TopoSort | **1.002** |
| v1 pruned / v1 raw | 0.587 (-41.3% DCE) |
| EIR instances / v1 pruned | **1.369** (+36.9% duplication) |
| GSIM Final / GSIM TopoSort | 0.474 (-52.6% GSIM opt) |
| GSIM Final / v1 pruned | 0.473 |

The v1 raw to pruned drop is our existing Stage-1 cleanup. EIR is built from
the *pruned* IR, so comparing EIR against raw v1 would wrongly credit fusion
with DCE.

## Op-class comparison

Canonical counts, same classification for every stage:

| Class | GSIM Topo | GSIM Final | AST | v1 raw | v1 pruned | EIR |
|---|---:|---:|---:|---:|---:|---:|
| mux | 16,773 | 4,367 | 16,457 | 54,922 | 26,466 | 39,320 |
| when | 2,252 | 1,656 | 0 | 0 | 0 | 0 |
| eq | 6,502 | 3,587 | 3,243 | 19,303 | 14,360 | 29,248 |
| add | 8,647 | 8,185 | 8,510 | 8,500 | 8,112 | 8,190 |
| sub | 735 | 235 | 572 | 555 | 167 | 199 |
| mul | 74 | 15 | 19 | 17 | 15 | 15 |
| and | 5,532 | 3,745 | 9,625 | 9,311 | 6,945 | 8,949 |
| or | 3,879 | 2,351 | 5,637 | 5,584 | 3,950 | 4,830 |
| xor | 108 | 37 | 39 | 39 | 35 | 63 |
| not | 1,708 | 288 | 5,573 | 7,694 | 2,039 | 2,928 |
| redand | 302 | 122 | 1,674 | 1,669 | 219 | 374 |
| redor | 535 | 354 | 1,402 | 1,373 | 471 | 724 |
| shl | 1,278 | 355 | 258 | 252 | 65 | 114 |
| shr | 600 | 411 | 319 | 319 | 117 | 123 |
| slice | 40,369 | 16,028 | 33,232 | 33,211 | 15,667 | 17,116 |
| concat | 1,294 | 1,035 | 2,489 | 1,319 | 872 | 1,091 |
| extend | 509 | 199 | 12,578 | 12,558 | 12,304 | 12,463 |
| replicate | 0 | 0 | 110 | 110 | 100 | 116 |

Composition ratios, pruned v1 / GSIM TopoSort:

| Class | Ratio |
|---|---:|
| eq | 2.21 |
| mux + when | 1.39 |
| and | 1.26 |
| not | 1.19 |
| add | 0.94 |
| concat | 0.67 |
| slice | 0.39 |
| extend | **24.2** |

Reading:

- Arithmetic is preserved: `add` 8,647 vs 8,112 (0.94x), `sub` 735 vs 167,
  `mul` 74 vs 15.
- FIRRTL keeps field selects explicit (`slice` 40,369) where Verilog/Verilator
  collapses them into concatenation/extension/word selects.
- Verilator makes every width cast explicit (`extend` 12,304 vs 509). This is
  the single largest representational difference. Most are 1-bit to N-bit
  zero/sign extensions.
- The `eq`/`mux` excess is case decoding: 14,037 of 14,360 pruned `eq` ops
  (97.8%) compare against a constant.

## Widths and 4-state

| Stage | Width mean | p50 | p90 | p99 | max |
|---|---:|---:|---:|---:|---:|
| GSIM Final | 6.20 | 2 | 8 | 64 | 1,017 |
| v1 pruned | 6.86 | 2 | 24 | 64 | 1,017 |
| EIR nodes | 10.85 | 2 | - | - | 1,017 |
| AST expression nodes | 10.16 | 2 | 61 | 64 | 1,017 |

Width shape is similar. GSIM TopoSort cannot be used for widths: 82.7% of its
ENodes still have width `-1`; `Final` resolves them (10.2% remain `-1`).

Signedness is negligible: 123 of 520,988 GSIM ENodes (0.02%) and 132 of
98,475 v1 ops (0.13%) are signed.

4-state: the Verilator AST declares 47,976 `logic` variables and zero `bit`
variables (69 untyped VARs), i.e. 100% of typed declarations are
4-state-capable. Neither the GSIM JSON nor EIR carries an X/4-state field;
both are 2-state-valued after elaboration. This is a semantic loss
independent of op counts and cannot be quantified from these dumps.

## Cone support

Roots are state next-state expressions + sinks + top outputs (comparable set
on every side). Support = distinct input/register/memory-read leaves in the
transitive fan-in, with clock/reset excluded.

| Metric | GSIM Topo | v1 pruned | EIR |
|---|---:|---:|---:|
| support names mean | 87.8 | 225.8 | 225.7 |
| support names p50 | 76 | 218 | 218 |
| support names p90 | 172 | 473 | 473 |
| support bits mean | 2,080 | 3,962 | 3,987 |
| support bits p50 | 1,080 | 3,289 | 3,305 |
| cone ops mean | 1,712 | 1,118 | 1,481 |
| cone ops p50 | 427 | 1,047 | 1,360 |
| register variables | 1,142 | 2,707 | 2,707 |

v1 and EIR agree almost exactly (225.8 vs 225.7 names, 3,962 vs 3,987 bits),
which validates the cone definition and shows fusion neither adds nor removes
support. Against FIRRTL, the inflation is **2.57x in names but 1.90x in
bits**.

The difference is granularity, not logic:

- v1 has 2.37x more register variables (2,707 vs 1,142).
- At least 125 split vector registers account for 977 of those v1 registers
  (`ram.UART.rxQueue_0..63`, `cpu.GPR.registerFile.registers_0..31`,
  `cpu.ICache.tag_0..31`, etc.; heuristic: shared base name + trailing
  `_<index>`).
- Bundle fields and array elements become separate narrow registers in
  Verilog; one FIRRTL aggregate register becomes many SV registers. Support
  name count inflates faster than support bit count because each name is
  narrower (23.7 bits/name in GSIM vs 17.5 in v1).
- GSIM support *bits* are a slight lower bound: 10 top inputs and 28
  memory-reader nodes have no dumped width (REG_SRC widths are resolved for
  1,140/1,142). The true bits ratio is therefore at or a little below 1.90x;
  the count ratio is unaffected.
- Cone op counts are not directly comparable for the same reason: one
  aggregate FIRRTL register cone is split across 16-64 narrower v1 cones.

So the "cone support inflation" is a field/register representation effect,
not evidence that the Verilog front end added real dependencies.

## Attribution: where does the EIR inflation come from?

EIR statistics (`out/eir/npc.eir.json`):

- unique represented pure ops: 92,418
- inline instances: 126,536
- extra inline instances: 34,118
- materialized nodes: 9,318 + 6 sinks

Per-op duplication (pruned v1 unique -> EIR instances):

| Op | unique | instances | extra |
|---|---:|---:|---:|
| mux | 26,466 | 39,320 | **12,854** |
| eq | 14,360 | 29,248 | **14,888** |
| slice | 15,667 | 17,116 | 1,449 |
| extend | 12,304 | 12,463 | 159 |

`mux + eq` account for 27,742 of the 34,118 extra instances (**81.3%**). The
fusion policy (`max_expr_ops=64`, `cost_budget=6`) duplicates cheap high-fanout
ops to keep the node count low; case-decode predicates are exactly the
high-fanout ops.

Case-decode signature (`mux` whose select is `eq` against a constant):

| Stage | mux | eq-select | share | eq-unique with const |
|---|---:|---:|---:|---:|
| v1 raw | 54,922 | 33,346 | 60.7% | 18,735 / 19,303 |
| v1 pruned | 26,466 | 16,975 | 64.1% | 14,037 / 14,360 |
| EIR instances | 39,320 | 28,302 | 72.0% | - |

`_GEN_` audit:

- v1 raw: 1,627 `_GEN_` wire vars; v1 pruned: 1,405.
- `var` ops reading a `_GEN_` variable: **0**. Wire values are inlined, so the
  name is not referenced structurally.
- GSIM/FIRRTL names containing `_GEN_`: **0**.
- EIR has 1,405 `_GEN_` variable names and 2,567 mux instances whose
  materialized condition is one of those nodes, but those are ordinary nodes,
  not a separate op population.

## Gating granularity

| Metric | GSIM Topo | GSIM Final | EIR |
|---|---:|---:|---:|
| materialized nodes | 144,178 | 48,063 | 9,318 |
| data ops | 92,268 | 43,715 | 126,536 inst |
| ops per node | 0.64 | 0.91 | 13.58 |
| ENodes per node | 3.61 | 5.13 | - |
| gating units | 1,033 supernodes | 1,033 supernodes | 795 g192 groups |
| work per gating unit | - | ~238 ENodes | ~160 ops |

EIR nodes are 5.2x coarser than GSIM Final nodes, but the *gating unit* count
is similar (795 vs 1,033) and work per unit is the same order (~160 vs ~238).
The real gating cost is the duplicated inline traffic (+36.9% op instances),
not the unit count.

GSIM's own optimizer removes 52.6% of TopoSort ops (92,268 -> 43,715), far
more than our Stage-1 DCE (157,482 -> 92,418, -41.3%). This is an optimizer
gap, not a front-end distortion; it deserves its own follow-up.

## Normalization-pass recommendations

Ordered by measured upper bound. All are read-only estimates, not
implementations.

1. **Case/one-hot normalization (highest value).**
   - Target: 64.1% of pruned v1 muxes and 97.8% of `eq` ops are case decode.
   - They produce 81.3% of EIR's inline duplication.
   - Upper bound: remove ~27.7k of 126.5k EIR instances (-21.9% op traffic) by
     materializing decode predicates once or one-hot encoding the case.
   - Trade-off: materializing shared predicates turns inline instances into
     nodes, so gating node count can rise. Needs an active-set measurement
     before claiming a runtime win. Priority: high.
2. **Implicit-width / extension folding.**
   - 12,304 unique `zext/sext` ops (13.3% of pruned data ops); 12,463 EIR
     instances (9.8% of F); FIRRTL needs only 509 `PAD` ops.
   - Fold casts into consumer width semantics. Upper bound -9.8% op traffic,
     zero node-count change. Low risk, modest win.
3. **Bundle slice/concat normalization.**
   - 17,116 `slice` + 1,091 `concat` = 14.4% of EIR instances.
   - FIRRTL actually has *more* slices (40,369), so this is a representation
     swap, not pure waste. Merge chained slices/field extracts. Expected gain
     a few thousand ops, no gating benefit. Priority: medium/low.
4. **`_GEN_` merge: do not do it.**
   - 1,405 names, zero structural reads, zero FIRRTL counterpart. There is no
     distinct mux population to merge; the underlying logic is already shared
     after extraction.
5. **Port GSIM's post-TopoSort optimizer ideas (separate project).**
   - GSIM halves its op count (92,268 -> 43,715) with constant folding, CSE,
     pattern detect and replication. Our DCE leaves 92,418. This is the
     largest single gap measured, but it is an optimizer issue, not a
     front-end issue.

## Caveats / scope

- No simulation or functional A/B was run in P13. This is a static census.
- GSIM `Init` stage is a trap: its JSON contains only source supernodes
  (1,142 reg sources, outputs, inputs) with trivial alias/constant trees.
  `TopoSort` is the first complete graph. The 8-ADD/9-MUX counts from `Init`
  are not a parser failure.
- GSIM TopoSort width is mostly `-1`; use `Final` for width distributions and
  TopoSort for pre-optimization op counts.
- EIR was built from `out/stage1/npc-n1.ir.json`, not `out/npc.ir.json`.
  Always compare EIR against pruned v1.
- Raw AST still contains `CASE`/`IF`; its mux/eq counts undercount the
  eventual netlist (4,164 CASE, 20,244 CASEITEM, 2,829 IF). Adding a
  mux+eq per case item gives ~149k estimated lowered ops, close to raw v1's
  157k, confirming that the AST-to-v1 expansion is control lowering.
- GSIM's FIRRTL module names are single-instance (4,048 modules, each
  instantiated once), so source op counts are already the flattened count.
- Debug outputs are not semantically identical between the two builds (see
  "Data sources"), so per-port cone joins were deliberately not used.

## Reproduce

GSIM dump (background, ~5 s each, 125 MB / 54 MB JSON):

```sh
FIR=/home/abc/npc-gsim-bench/npc/build/0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/riscv32e_npc_SimTop.fir
cd /home/abc/xiangshan-gsim-bench/gsim
flock /home/abc/gsim-probe/build.lock ./build/gsim/gsim \
  --dump --dump-json --dump-assign-tree --threads=4 \
  --dump-stages=TopoSort --dir=/home/abc/p13/gsim_topo "$FIR"
flock /home/abc/gsim-probe/build.lock ./build/gsim/gsim \
  --dump --dump-json --dump-assign-tree --threads=4 \
  --dump-stages=Final --dir=/home/abc/p13/gsim_final "$FIR"
```

Verilator AST (already present; regenerate with the G1 command plus
`--flatten`):

```sh
cd /home/abc/ysyx-workbench/npc/build/2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991
env VERILATOR_ROOT=/home/abc/verilator /home/abc/verilator/bin/verilator_bin \
  --json-only --flatten --no-timing -Wno-fatal \
  --top-module riscv32e_npc_SimTop -I. -Iverification \
  riscv32e_npc_SimTop.sv --Mdir /path/to/out
```

Census and report (from this worktree):

```sh
cd /home/abc/gsim-sv-proto-p13
python3 bench/p13_fe_census.py \
  --gsim-topo /home/abc/p13/gsim_topo/riscv32e_npc_SimTop_0TopoSort.json \
  --gsim-final /home/abc/p13/gsim_final/riscv32e_npc_SimTop_0Final.json \
  --ast /home/abc/gsim-sv-proto/ir/tmp/objflat/Vriscv32e_npc_SimTop.tree.json \
  --ir /home/abc/gsim-sv-proto/out/npc.ir.json \
  --ir-pruned /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
  --out-dir bench/results/p13
python3 bench/p13_attrib.py \
  --ir /home/abc/gsim-sv-proto/out/npc.ir.json \
  --ir-pruned /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
  --gsim-topo /home/abc/p13/gsim_topo/riscv32e_npc_SimTop_0TopoSort.json \
  --out bench/results/p13/attrib.json
python3 bench/p13_report.py --dir bench/results/p13
```

Raw results: `bench/results/p13/*.json` (small); the 125 MB / 54 MB GSIM
dumps stay under `/home/abc/p13/` and are not committed.
