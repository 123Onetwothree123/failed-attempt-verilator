# E3 status - EIR optimization + grouping

Worktree: `/home/abc/gsim-sv-proto-s2e3`, branch `e3-opt`.
Updated: 2026-12-05 (checkpoint after Milestone A, before the full NPC run).

## State

- Contract docs copied into this branch: `STAGE2-PROGRAM.md`, `docs/EIR.md`
  (lead revision `3b07a6f`, including `mem_read.var`, input leaves and the
  every-reg commit rule).
- `gen/eir/group.py`: contract-complete grouping artifact. Builds the
  value-dependency DAG over non-input nodes and sinks, hard-contracts
  outdeg=1 / indeg=1 / same-pred siblings under a node and/or op cap,
  topologically orders, runs the prefix DP (cut, check, amplification,
  boundary terms), then boundary refinement. Output is exactly
  `gsim-sv-eir-groups` v1 with `format/version/cap/node_group/sink_group/
  groups/stats`. Input nodes are **not** group members: they are excluded from
  `groups[].nodes` and from size/ops counts; `node_group[input]` is populated
  with its minimum consumer group (or 0) for consumers that index the array.
  Reg and mem_read nodes remain members.
- `gen/eir/opt.py`: first optimizer cut with constant folding, algebraic
  identities, slice/zext/sext/mux canonicalization, node CSE, repeated-subtree
  extraction, single-use inlining, max-expr-ops re-cutting, DCE and
  topological renumbering. `bits` narrowing is not implemented (experimental
  per program).
- `tests/eir_opt/eir_ref.py`: independent contract validator + EIR->v1
  flattener + `gen.interp` trace comparison, so E3 can test before E1's
  artifacts exist.
- `tests/eir_opt/test_group.py`: JSON contract, membership, cut recount,
  topological order, determinism, node/op cap, objectives, report and
  optional E1-artifact tests. All green.
- Hand-made fixtures: `tests/eir_opt/fixtures/simple.eir.json`,
  `optcases.eir.json`.

## Commands

```sh
python3 tests/eir_opt/run_tests.py          # 17 tests incl. E1 NPC topology
python3 tests/eir_opt/test_group.py
python3 tests/eir_opt/test_opt.py

python3 -m gen.eir.group --eir <eir> --out <groups.json> \
    --cap 35 [--cap-ops 64] [--objective cut|amp]

python3 -m gen.eir.opt --eir <eir> --out <opt.eir.json> \
    [--max-expr-ops 64] [--report <report.json>]

# Official NPC groups already written:
# out/eir/g{24..384}.json, out/eir/g{32,40,48}_amp*.json,
# manifest out/eir/E3-GROUPS.md
# Fixture-only optimizer artifacts: out/eir/fixtures_opt/*.opt.eir.json,
# report out/eir/opt-fixtures.json
```

## Fixture results (hand-made, flatten equivalence)

| fixture | F_tree | M | M_comb | after F_tree | after M | trace EQ |
|---|---:|---:|---:|---:|---:|---|
| simple.eir.json | 8 | 13 | 4 | 6 | 10 | PASS (2 seeds x 20 cyc) |
| optcases.eir.json | 11 | 12 | 6 | 2 | 8 | PASS (2 seeds x 20 cyc) |

Pass hits on `optcases`: fold, xor(x,x), mux same arms, slice(zext), alias
slice full, mul(x,1), node CSE, inline, DCE.

E1 fixture suite (13 files, `out/eir/fixtures/*.eir.json`), independent
flatten + `gen.interp` traces (2 seeds x 30 cycles, outputs/stdout/stderr/
regs/mems): **13/13 PASS**. Most are already at fixed point after E1's builder;
only `dormant` (19->17 tree ops) and `side_effect` (3->2) move. Examples:
`alu` 3/6, `mem` 1/8, `signed` 4/8, `wide_1017` 23/34 (F_tree/M), unchanged.

Full-NPC opt is **not** part of the recommendation: the first attempt was
aborted after 21+ min of CPU because the inline/extract passes are
quadratic on 126k tree ops. The lead confirmed not to rerun it. Opt is reported
only on the 13 E1 fixtures and the two hand-made fixtures.

## E1 NPC EIR (read-only input)

`/home/abc/gsim-sv-proto-s2e1/out/eir/npc.eir.json`:

- M = 9,324 (M_comb 6,601, M_state 2,717, M_sink 6, R 2,707)
- F = 129,256 (F_tree 126,536); tree max 64 ops, depth max 38; avg ~19 ops
- node tree-size buckets: 745 x1, 1,942 x2-4, 2,351 x5-8, 862 x9-16,
  3,076 x17-32, 332 x>x32

### Official groups (published under `out/eir/`, node cap 35)

Files `out/eir/g{24,32,40,48,64,96,128,192,256,320,384}.json`. They are
byte-for-byte identical (node_group/sink_group) to the lead's
`/tmp/opencode/g_*.json` for every overlapping cap. Input nodes are excluded
from `groups[].nodes`; C is the official artifact `cut_edges`, C_state is
reported separately.

| file | groups | C | C_state | max_ops | avg_ops | max_members |
|---|---:|---:|---:|---:|---:|---:|
| g24.json | 5,222 | 31,345 | 8,514 | 64 | 24.8 | 24 |
| g32.json | 4,842 | 30,995 | 8,131 | 64 | 26.7 | 32 |
| g40.json | 4,333 | 29,941 | 7,913 | 64 | 29.8 | 32 |
| g48.json | 3,967 | 28,933 | 7,741 | 64 | 32.6 | 35 |
| g64.json | 2,498 | 28,291 | 7,326 | 64 | 51.7 | 35 |
| g96.json | 1,670 | 26,697 | 6,598 | 96 | 77.4 | 35 |
| g128.json | 1,217 | 25,951 | 6,241 | 128 | 106.2 | 35 |
| g192.json | 795 | 24,553 | 5,834 | 192 | 162.6 | 35 |
| g256.json | 615 | 23,310 | 5,532 | 256 | 210.2 | 35 |
| g320.json | 518 | 23,092 | 5,319 | 320 | 249.5 | 35 |
| g384.json | 448 | 22,608 | 5,323 | 384 | 288.5 | 35 |

Only g24/g32 exceed the C target; g40 is under 30k. The node cap alone is not
useful (huge groups, max_ops ~1.5k); the op cap is the real knob.

### Empirical E2 result (lead, g64)

E2 `g64` full NPC: PASS, 8.748 s, 1.48x Verilator, A = 25,193 ops/cycle,
G = 598 checked / 290 active, 2,498 groups, avg 51.8 ops. Per-op cost ~0.23 ns;
A is the problem. Lead prefix walls: g192/g256/g320 ~1.03-1.04 s, g64 1.186 s.
Grouping has plateaued; g192/g256 are the recommended E2 builds.

### Activity-aware amp variants (published for optional builds)

`objective=amp` uses the DP term `acc_ops * span`; larger weight splits groups
further. It lowers avg ops but raises group count/check cost, so the empirical
prefix walls above favor g192/g256 over these unless A drops enough to pay for
the extra checks. Files: `out/eir/g{32,40,48}_amp{1,3,10,30}.json` where
produced.

| file | groups | C | C_state | max_ops | avg_ops | max_members |
|---|---:|---:|---:|---:|---:|---:|
| g32_amp3 | 5,266 | 30,511 | 8,376 | 64 | 24.6 | 32 |
| g32_amp10 | 6,473 | 30,484 | 8,890 | 64 | 20.0 | 32 |
| g40_amp3 | 4,910 | 29,441 | 8,262 | 64 | 26.3 | 32 |
| g40_amp10 | 5,460 | 29,183 | 8,774 | 64 | 23.7 | 32 |
| g48_amp1 | 4,159 | 28,681 | 7,885 | 64 | 31.1 | 35 |
| g48_amp3 | 4,530 | 28,601 | 8,153 | 64 | 28.5 | 35 |
| g48_amp10 | 4,952 | 28,525 | 8,540 | 64 | 26.1 | 35 |
| g48_amp30 | 4,977 | 28,191 | 8,583 | 64 | 26.0 | 35 |

Structural proxy only: no activity simulator was built (lead: do not spend
more time on it). E2 must measure A on any amp candidate before choosing it.

## Equivalence

- Hand-made fixtures: EIR -> v1 flatten -> `gen.interp` traces identical
  before/after every pass (outputs, stdout/stderr, regs, mems), 2 seeds x 20
  cycles.
- E1 fixture suite: 13/13 PASS with the independent flattener, 2 seeds x 30
  cycles, including register and memory state.
- Full NPC opt: aborted, not tested; not recommended. E1's own flatten is not
  imported; `tests/eir_opt/eir_ref.py` is an independent implementation of the
  frozen contract.

## Blockers / caveats

- The first full-NPC `opt.py` run was aborted (quadratic inline/extract). It is
  not rerun per the lead. The code now uses a per-node occurrence index for
  inlining (no full scan per candidate) and caps repeat extraction at 256
  candidates, but that is **unverified on the full NPC**; opt evidence remains
  fixture-only.
- No activity simulator (lead: do not spend more time on it). The amp variants
  are structural only; E2 must measure A.
- Grouping currently includes all six NPC sinks and all reg/mem_read nodes;
  input nodes are excluded per the lead checkpoint.

## Next

1. E2 builds g192 and/or g256; E3 keeps the official `out/eir/g*.json`
   artifacts stable and byte-identical to the tested `/tmp/opencode/g_*.json`.
2. If E2 wants an amp candidate, build at most one of g48_amp3/g48_amp10 and
   compare A against g192/g256 before accepting the extra checks.
3. Optional, only if a booting NPC part is free: make opt linear (consumer
   index for inlining, cap the repeat-extraction candidate set) and re-test
   fixtures; do not run it on the full NPC without lead sign-off.
