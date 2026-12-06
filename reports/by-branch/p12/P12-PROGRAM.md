# P12 program: execution-layer spike (mux laziness / LUT / SWAR)

Date: 2026-12-06. Owner: P12 lead. Base: master `3a1f501` (P7 frozen model:
g192, maskor, lazy-pre, commit-changed; P8 release flags). Worktree
`/home/abc/gsim-sv-proto-p12`, branch `p12`.

Status: program definition, then D1 measurement.

## 0. Question

Three execution-layer ideas that the GSIM line has not tried. Every one is
measured before any prototype exists. The frozen model is not modified; all
codegen changes are opt-in and default-off.

- **D1-A mux arm waste.** Does the group body compute both arms of a `mux` and
  then select, so the unselected arm's ops are paid every cycle?
- **D1-B support set.** How many external inputs (distinct fields / inputs)
  does a node's cone actually depend on? Is a k=6 LUT (64 entries) reachable?
- **D1-C narrow packing.** Are 1-bit and 2-8 bit ops independent enough to
  pack 64 (or 8) per word (SWAR)?

## 1. Fixed conditions

- Frozen inputs: `out/eir/npc.eir.json` sha `6da3283d...`, g192 groups sha
  `2b112c92...`, 795 groups, 9,318 nodes, 98,475 represented ops, 5,201
  fields, F=126,536.
- Primary workload: full NPC `microbench-riscv64gc-npc.bin`, 1,510,403
  cycles, UART 513 B sha `0a299bbf...`, halt PC `0x80003aa6`. Screen: 200k
  prefix, UART sha `1d40202d...`.
- Compiler: clang 23 `-O3 -std=c++17`, plain (PGO/LTO out of scope), matching
  P9/P10.
- Build: `-j2` + `flock /home/abc/gsim-probe/build.lock`.
- Timing: `flock /home/abc/gsim-probe/bench.lock -c 'taskset -c 21 ...'`;
  `pgrep` before each run; discard any round with `wall/user >= 1.15`.
- Resources: stop if `free -g` available < 6 GB; artifacts on `/home`, clean
  up models/binaries after the summary table is captured.
- Zero logic comments in generated C++; correctness is bit-identical UART.
- No default codegen change: every new knob defaults to the frozen output and
  is byte-compared against the current generator before use.

## 2. D1-A: mux arm waste

Two-layer measurement, because C++ `?:` short-circuits but the compiler may
still speculate.

1. **Static shape.** From the EIR, for every `mux` op in every tree/sink:
   classify each arm as `node`/`const`/`op`; record the op count of each arm;
   record the consumer set of the materialized nodes reachable from arms.
   Identify **arm-only nodes**: materialized nodes whose every consuming path
   reaches a root through a mux arm. Those are evaluated eagerly, so their
   ops are real waste when the arm is not selected.
2. **Dynamic counts.** Add opt-in `--measure-mux` to `gen/eir/codegen.py`
   (default off, byte-identical output). It assigns every mux site an id and
   emits a counter increment on mux execution and on each selected arm. Run
   the 200k prefix, then report per step:
   - mux executions, then/else selection split;
   - unselected-arm static ops weighted by execution (counterfactual waste if
     arms were materialized);
   - arm-only node evaluations and their ops (actual eager waste);
   - the same as a percentage of A.

Deliverable: **unselected arm ops as % of A**, split into actual (arm-only
nodes, paid today) and counterfactual (inline arms, not paid today). D1-A
predicts ≥5% only from the actual part.

## 3. D1-B: support set distribution

For every materialized node, compute the transitive set of state/input leaves
(`input` + `reg` + `mem_read` nodes) in its cone, both as:
- distinct leaf nodes (field count), and
- distinct leaf **bits** (sum of leaf widths, deduplicated per bit), which is
  the true LUT index width.

Report histograms of ≤2/≤4/≤6/≤8/>8 for both metrics, weighted by node count
and by cone op count, and per group (external input count: fields read from
outside the group + input leaves + reg leaves).

Estimate LUT size: for every cone with ≤6 bit support and 1-bit result, a
64-entry table; total table bytes, tables per step (dynamic, weighted by
execution), and lookup count per step. A wider-result variant indexes the same
table and reads `width` consecutive bits only if the cone is a bit-slice of a
single Boolean function — count those separately.

D1-B predicts ≥5% only if the dynamic op coverage of ≤6-bit cones is ≥5% of A.

## 4. D1-C: narrow op packing

Static independence analysis over each group:
- build the dependency DAG over ops inside all trees of a group (op -> op
  through tree structure; node -> node through EIR edges);
- bucket 1-bit ops and 2-8 bit ops by operator and result width;
- greedy-pack independent ops at the same topological depth into 64-bit
  (1-bit) / per-lane (2-8 bit) words, and report the maximum coverage.

Report: share of 1-bit and 2-8 bit ops that can be packed into full words, and
the same share of A when ops are weighted by group execution frequency. D1-C
predicts ≥5% only if a full-word pack covers ≥5% of A **and** the packed
operands are already in the same word (otherwise the pack/unpack shifts cost
more than the ops saved).

## 5. D2 prototypes (only when the matching D1 item is ≥5%)

- **D2-A lazy mux**: if arm-only nodes exist at ≥5% of A, add opt-in codegen
  that inlines a single-use arm-only node into the `?:` (skips its eager
  evaluation), 200k prefix; ≥1% goes to full NPC.
- **D2-B LUT**: if ≤6-bit cones cover ≥5% of A, emit a 64-entry table for one
  chunk's cones plus `(table >> index) & 1` / per-width read; measure prefix,
  `.text`, icache, correctness.
- **D2-C SWAR**: only if D1-C shows ≥5% full-word coverage with same-word
  operands; pack one chunk's 1-bit ops into one word and measure. If the
  independence/operand structure does not exist, write "structurally
  unsupported" and stop.

## 6. Gates

- D1 item predicts <5%: skip its D2.
- D2-A/B prefix ≥5%: worth a full v2 proposal.
- All D1 items <2%: write "no execution-layer headroom", stop.
- Time box 3 days.

## 7. Reporting

1. D1-A/B/C numbers: waste rate, support distribution, packable share.
2. D2 prefix wall, `.text`, correctness.
3. Recommendation on a per-node v2, and which item first.
4. Branch/commits.

## 8. Artifacts

- `P12-PROGRAM.md` (this file), `P12-REPORT.md` (final), `STATUS.md`.
- `bench/p12_census.py`: D1-A/B/C static census, read-only over the EIR.
- `bench/p12_mux_measure.py` + `--measure-mux` codegen knob: dynamic D1-A.
- `bench/results/p12/`: raw census JSON + counters; models under `out/p12/`.
