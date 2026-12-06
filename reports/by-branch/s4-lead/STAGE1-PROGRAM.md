# Stage 1: node-level reduction + runtime/codegen

Status: active. Owner: lead. Started: 2026-12-05.
Base: `master` @ `bbb7fc7` (Stage 0 frozen, correctness PASS, 0.56x).
Scope: continue the existing G1-G4 prototype. No execution-model rewrite.

## 1. Why Stage 0 was 0.56x, corrected

Stage 0 concluded "the graph is 13x GSIM's". The census below shows that this
comparison mixed two different units. GSIM's 10,246 "nodes" are *materialized
values* (one C++ expression tree each); our 137,836 "ops" are primitive
operations (the equivalent of GSIM `ENode`s). The fair node counts are
24,063 variables (21,329 wires / 2,707 regs) versus GSIM 10,246 nodes, and the
real runtime gap is per-op cost plus grouping, not a 13x raw op count.

Measured census of `out/m2/npc.ir.json` (this is N1's starting point):

| metric | value |
|---|---:|
| ops / data ops / consts | 137,836 / 137,222 / 614 |
| vars (wire/reg/input/output/mem) | 24,063 (21,329 / 2,707 / 10 / 11 / 6) |
| op width <= 1 / 2..8 / 9..64 / >64 | 71,526 / 49,776 / 16,056 / 478 |
| edges / ops with fanout > 1 | 253,169 / 15,915 |
| dead pure ops | **7** |
| pure multi-use values (must stay materialized) | 12,762 |
| exact duplicate expressions | 11,747 instances |
| groups / avg / max | 4,698 / 29.2 / 35 |
| real cross-group edges | **67,650** (codegen claims 0) |
| groups checked / active per cycle | 926 / 437 |
| primitive ops evaluated per cycle | 12,690 |

Top op counts: `mux` 36,569, `slice` 30,799, `eq` 18,817, `zext` 12,520,
`and` 8,880, `add` 8,426, `or` 5,239, `not` 4,628, `var` 2,713,
`reg_next` 2,707.

Structural facts that drive the plan:

1. **Most ops are wire expression trees.** 21,329 wire vars have a driver op;
   only 21,336 ops have a `dst`. The graph is a forest of small RTL cones.
2. **Almost nothing is dead.** DCE alone removes 7 ops. Reduction must come from
   algebraic simplification, CSE, and fusing single-use chains into consumers.
3. **Grouping is broken.** `gen/group.py::_dp` charges
   `out_count[j] - incoming_from(j, i)`; `incoming_from` is built from
   successor groups, so the term is identically 0 and `cut_edges` is always 0.
   The reported grouping is an arbitrary sequential packing. There are 67,650
   real cut edges, i.e. ~14 field write+compare+branch per group per activation.
4. **Commit scans all registers.** `commit()` compares all 2,707 regs every
   cycle even if their `reg_next` group was not evaluated (~4.1B compares).
5. **Wide lanes are global.** 478 wide ops use the 16-lane `GsimWide`; most are
   65-138 bits, so they pay 16-lane work.
6. **Per-op codegen materializes every op.** Each op gets a local and each
   cross-group value a field with a compare. C++ cannot fuse across `gN()`
   functions. GSIM emits whole expression trees with no intermediate values.

The target is therefore:

- cut the number of *materialized values* (fields/shared temps) and cross-group
  field traffic;
- fuse single-use primitive chains into consumer expressions so the C++
  compiler sees straight-line arithmetic;
- simplify the primitive graph where it is algebraically redundant;
- stop scanning all registers, and make group checks cheap;
- specialize wide values by width.

Per-primitive-op cost and active amplification are the two levers; raw node
count alone is not.

## 2. Metric definitions (fixed for Stage 1)

All reports use these names. They are computed by `gen/opt/census.py`.

- **F (flat ops)**: primitive ops in the v1 JSON. Starting value 137,836.
- **M (materialized nodes)**: values that must exist as a separate C++ value
  after single-use fusion: every pure op with fanout > 1, every register, every
  memory variable, every input, every top output, and every sink. This is the
  GSIM-comparable "node" count. Starting value **15,510** =
  12,762 multi-use values + 2,707 regs + 6 mems + 10 inputs + 11 outputs +
  14 sinks. The current codegen materializes all 137,836 ops instead, so the
  deliverable is to make codegen match M (fusion), not to inflate M.
- **A (active primitive ops/cycle)**: profile `ops_evaluated / cycles`.
  Starting value 12,690.
- **C (cross-group edges)**: real edges whose endpoints are in different
  groups. Starting value 67,650. Must be reported, never self-reported from the
  buggy DP.
- **G (groups checked / active per cycle)**: profile counters. 926 / 437.

Gate 1 (revised to be unit-correct):

- **M < 20k**: already 15,510 by construction, but only becomes true of the
  generated model once codegen fuses single-use ops. Target M ~10k after CSE
  and simplification.
- **F reduced as far as the passes allow**; report the per-pass table. Stretch
  F < 40k. The original "F < 20k" target is not achievable for a flat
  primitive-op IR because GSIM keeps those ops inside expression trees; the
  honest equivalent is M < 20k, which is the first bullet.
- **C reduced by >= 2x** (67,650 -> < 30k) and **A <= 6,000/cycle** as the
  first checkpoint, then **A <= 3,000/cycle** for the 2x target.

Gate 2 is unchanged and is the real gate: full NPC prototype **>2x** Verilator
(wall < ~6.95 s), correctness bit-identical (UART 513 B, checksum
`201d82f4a3363350`, halt PC `0x80003aa6`, 1,510,403 cycles).

If 1.2-2x: explain the gap with the above metrics and continue only if the gap
is closeable. Below 1.2x after the timebox: stop and write the measured result.

## 3. Workstreams and file ownership

Shared skeleton (lead-owned, already on `master`): `gen/opt/util.py`,
`gen/opt/pipeline.py`, `gen/opt/census.py`, `gen/opt/run_opt.py`. Passes must not
change these interfaces without asking the lead; add new files instead.

### N1 `n1-reduce` -- `/home/abc/gsim-sv-proto-n1`

Owns: `gen/opt/simplify.py`, `gen/opt/cse.py`, `gen/opt/dce.py`,
`gen/opt/alias.py`, `tests/opt/`.

1. Census first. Extend `gen/opt/census.py` with pattern/fanout/width reuse
   tables, write `STATUS.md` with "where the 137k ops are and what is
   removable". This is the input to N2/N3; commit it early.
2. Passes, in this order: constant folding -> algebraic identities -> slice /
   concat / zext-sext / mux canonicalization -> CSE of pure ops -> DCE.
   - constants: op with all-const args, const slices/concats, `mux` const cond,
     `and/or` with 0/all-ones, `eq` same operands, shifts by 0, etc.
   - slice: `slice(slice)`, `slice(zext/sext)`, `slice(concat)`,
     `slice(const)`, `slice(shl/shr const)`, full-width slice -> arg.
   - mux: `mux(c, x, x)`, `mux(const, a, b)`, `mux(c, 0, 1)`, nested mux
     sharing, `mux(c, a, 0)` feeding `redor`/`eq 0` where safe.
   - zext/sext: cancel double extension, extend-of-const, strip when width
     already equals.
   - CSE: structural hash of `(op, width, signed, args, lsb, count)`; merge
     pure ops with identical args. Only reap the win when the representative
     dominates all users (topological ids guarantee this).
   - DCE: remove ops with no side effect and no users; drop unreferenced vars.
3. Outputs: `out/opt/npc.ir.json` (valid v1, passes `ir/validate.py`), a
   per-pass census table, and a diff of F/M/C at each step. Do not edit
   `gen/codegen.py` or `gen/group.py`.
4. Correctness: every pass tested on `tests/fixtures/*.ir.json` via
   `gen/interp.py` off/on traces; `tests/run_all.py` must still pass. A pass
   that changes semantics is rejected.

### N2 `n2-expr` -- `/home/abc/gsim-sv-proto-n2`

Owns: `gen/opt/patterns.py`, `gen/opt/bits.py`, `gen/opt/cost.py`,
`tests/expr/`.

1. Implement the GSIM inline/extract cost model as `gen/opt/cost.py`:
   `materialize_cost = cost(expr) * uses` versus `extract_cost = cost(expr) +
   node_cost`, parameterized by fanout and width class. N3 imports it from
   codegen; the default must be conservative (materialize on fanout > 1 unless
   both users are in the same group and the expression is cheap).
2. Pattern passes (`patterns.py`), registered through `gen/opt/pipeline.py`:
   - one-hot: `slice(shl(1, s), i) -> eq(s, i)` (GSIM pattern 1);
   - `eq(concat(a,b), const)` -> `and(eq(a,c1), eq(b,c2))`; same for OR/shl
     patterns (GSIM pattern 2);
   - `eq(slice(x), const)` -> `eq(and(x, mask), const << lsb)`; keep only if
     it removes a slice or merges with a wide compare;
   - shift+slice: `slice(shl(x, c), hi, lo)` -> `slice(x, hi-c, lo-c)` when
     the range is valid; `slice(shr(x, c), ...)` likewise;
   - mux/concat canonicalization: `concat(slice(a), slice(b)) -> a`, common
     mux trees, `mux(c, concat(...), ...)` bit splitting.
3. Bit-level (`bits.py`): used-bits analysis per op/value. Split wide values
   (> 64 bits, 478 ops now) so a 65/71-bit value does not use 16 lanes. The
   safe form is to narrow ops whose unused high bits are provably zero because
   every consumer slices them away; keep the v1 op semantics exact. Target:
   wide ops > 64 bits below 100 and no op wider than 192 except the 1017-bit
   queue unless its lanes are actually used.
4. Do not edit `gen/codegen.py`, `gen/group.py`, `gen/opt/simplify.py`.
   Coordinate with N1 through `gen/opt/` files only; both must produce a
   pipeline that composes in the lead's merge.

### N3 `n3-codegen` -- `/home/abc/gsim-sv-proto-n3`

Owns: `gen/group.py`, `gen/codegen.py`, `gen/rt/*.h` (new runtime helpers),
`tests/gen/`.

1. Grouping:
   - fix `_dp` cost: real cut edges plus a per-group check term and an
     activity-amplification term. The cost of putting `[i, j)` in one group is
     `cut_edges(i,j)`, not the current always-zero expression;
   - add a refinement pass (gain moves of boundary ops) if the DP still leaves
     long single-use chains split;
   - measure cap in {8, 12, 16, 24, 35} and report wall and A for each.
2. Active checks: 64-bit active words, skip empty words with `ctz` iteration,
   optional two-level bitmap if measurement justifies it. Keep the 8-bit
   profile counters exact.
3. Commit: only commit a register whose `reg_next` group was evaluated. Use a
   dirty list / per-group epoch instead of scanning all 2,707 registers.
   Memory and side-effect commits stay correct.
4. Codegen value fusion: for an op that is single-use and in the same group,
   inline its C++ expression recursively into the consumer instead of emitting
   a local; materialize only fanout > 1, cross-group, registers, memories and
   top outputs. Import N2's `gen/opt/cost.py` when present, but ship a working
   default without it. This should remove most of the 67k field compare+branch
   sites.
5. `GsimWide`: specialize by width class (<=64, <=128, <=192, >192) instead of
   one global 16-lane type. Use the actual lane count per value/op.
6. Keep `tests/run_all.py` and `tests/diff/run_diff.py` green. Report the
   before/after `.text`, model size, compile time, wall, A, C, G.

### N4 `n4-bench` -- `/home/abc/gsim-sv-proto-n4`

Owns: `bench/stage1.py`, `bench/results/stage1/`, `STATUS.md`.

1. Build a single-command evaluator:
   `python3 bench/stage1.py --ir <ir> --out <dir> [--rounds N] [--cap C]`.
   It prunes (only if the input is the raw G1 IR), runs codegen, compiles with
   `g++ -O3 -std=c++17`, runs the full NPC image, and reports: wall, cycles,
   UART bytes/sha, checksum, halt PC/code, `.text` size, model source size,
   max RSS, and PASS/FAIL against the golden numbers. `--rounds 3` does the
   interleaved Verilator/GSIM/prototype A/B via the existing runner.
2. Establish the Stage 1 baseline on the current `master` IR in a fresh
   `out/stage1/base/` (one run is enough for calibration; keep raw logs).
3. Gate every integrated candidate: full correctness (never shorten or weaken
   the image), then 3 interleaved rounds on `taskset -c 2`. Preserve the first
   mismatch exactly. Do not run two NPC/compile jobs at once.
4. Provide `bench/stage1_compare.py` that takes two result JSONs and prints the
   gate table (wall, speedup, cycles, UART, A, C, M, text). This is what the
   lead uses at integration.

## 4. Schedule and checkpoints

Timebox: 2-3 days wall. Workers report by writing `STATUS.md`; the lead reads
it at checkpoints and does not poll.

- T+6h: N1 census committed and shared; N4 baseline JSON; N3 grouping fix and
  cap measurement on the current IR; N2 cost model + first two patterns.
- T+18h: N1 F and M reduced, `out/opt/npc.ir.json` valid; N2 bit-level first
  cut; N3 fusion + dirty commit; first integrated prototype measurement.
- T+30h: lead merge, full correctness, 3-round A/B, Gate 1/Gate 2 report.
  If the prototype is still <1.2x and the metrics say the remaining gap is
  structural, stop and document.

## 5. Integration protocol

- Each worker commits to its own branch and pushes it for backup; never merge
  another workstream, never edit another workstream's files.
- Merge order: N1 (IR reduction) -> N2 (patterns + bit-level) -> N3 (codegen).
  The lead reruns `tests/run_all.py`, `tests/diff/run_diff.py` and
  `ir/validate.py` at each merge.
- Final pipeline (lead-owned, reproducible):

  ```sh
  python3 -m gen.opt.run_opt --ir out/m2/npc.ir.json \
      --out out/stage1/npc.ir.json \
      --passes fold,simplify,alias,cse,patterns,bits,dce
  python3 -m gen.codegen --ir out/stage1/npc.ir.json \
      --out out/stage1/model --max-supernode <best from N3>
  g++ -O3 -std=c++17 -I out/stage1/model out/stage1/model/model.cpp \
      bench/npc_main.cpp -o out/stage1/npc_proto
  ```

  The pass order may gain a second round (`fold` again after `patterns`), but
  the exact order used for the final result must be written in the report.
- Optimized IR must remain valid v1 (`docs/IR.md`); no schema bump in Stage 1
  unless the lead explicitly approves it. `fwrite` enable stays optional.
- The lead owns `STAGE1-PROGRAM.md`, `STATUS.md`, final artifacts under
  `out/stage1/` and `bench/results/stage1/`.

## 6. Resource and safety rules

- All builds `-j2`; wrap codegen/compile/NPC runs in
  `flock /home/abc/gsim-probe/build.lock`; one NPC/RTLMeter run at a time.
- Check `free -g` before builds; stop if available < 6 GB.
- All work under `/home`; clean old workRoots; no large `/tmp` workRoot.
- No Verilator default-path changes, no PR, no comments, no force-push.
- Zero logic comments in code; license headers, lint banners and public API
  docs only.
