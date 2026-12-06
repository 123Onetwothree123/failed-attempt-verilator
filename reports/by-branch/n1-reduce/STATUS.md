# N1 status -- IR census, folding, CSE, DCE, alias

Branch: `n1-reduce`. Worktree: `/home/abc/gsim-sv-proto-n1`.
State: **done** for the N1 passes. `out/opt/npc.ir.json` is valid v1 and the
interpreter differential passes; F 137,836 -> 98,475.

## Census of `out/stage0.ir.json` (137,836 ops)

Command:

```sh
python3 -m gen.opt.census --ir out/stage0.ir.json --groups \
    --json-out out/n1/census.json
```

| metric | value |
|---|---:|
| ops / consts / data ops | 137,836 / 614 / 137,222 |
| vars (wire/reg/input/output/mem) | 24,063 (21,329 / 2,707 / 10 / 11 / 6) |
| edges / ops with fanout > 1 | 253,169 / 15,915 |
| max fanout | 8,355 |
| pure multi-use values | 12,760 |
| M (materialized nodes) | 15,510 |
| dead pure ops / dead-by-cone | 7 / 9 |
| exact duplicate expression instances | 11,747 |
| unique expressions | 120,042 |
| wide ops (>64) / very wide (>128) | 478 / 185 |
| width <=1 / 2..8 / 9..32 / 33..64 / 65..128 / >128 | 71,526 / 49,776 / 6,744 / 9,312 / 293 / 185 |
| groups / avg / max / cross-group edges | 4,698 / 29.21 / 35 / 67,650 |

Top ops: mux 36,569, slice 30,799, eq 18,817, zext 12,520, and 8,880,
add 8,426, or 5,239, not 4,628, var 2,713, reg_next 2,707, redand 1,490,
redor 1,325, concat 1,250.

### Where the ops are

- 21,329 wire vars have a driver op; the op stream is mostly small RTL cones
  with only 15,915 multi-use values (12,760 pure). Almost nothing is dead:
  DCE alone removes 7-9 ops.
- Duplicate expression instances by op: slice 5,907, eq 2,488, not 1,481,
  redor 581, mux 356, redand 320, and 284, or 99, lt 80, ge 75, ...
  CSE is the largest single reduction lever.
- Pattern census: 14,415 slice(mux), 10,436 slice(not), 11,933 zext(slice),
  18,313 eq(const), 19,970 mux(const branch), 1,418 slice(slice),
  647 slice(concat), 8,112 mux(const,const), 2,348 eq(slice,const).
- All-const-argument pure ops: only 38 (ne 1, redand 34, redor 1, zext 2), so
  pure constant folding alone is tiny; constant-propagation through slice /
  mux / identity rules is where the constant wins are.
- Alias candidates (exact structural bit copies) before simplification: 0.
  Alias only becomes useful after slice/zext/mux rewrites create copies.

### What is removable

1. CSE: 11,747 duplicate instances (no duplicate group touches a top output).
2. Slice/zext/mux rewrites: slice(slice) 1,418, slice(concat) 647,
   zext(slice) 11,933 (slice of zext after rewriting), slice(not) 10,436
   (bit-level, N2's domain), mux(const) 19,970, mux(const,const) 8,112.
3. DCE after the above removes the ops that become unused.
4. The remaining mass (mux 36,569, eq 18,817) is real RTL; F reduction there
   needs N2 patterns and bit-level narrowing.

## Per-pass table

Run on the final code, each row from `out/stage0.ir.json` with the pass prefix
shown. `dup`/`dead` after `cse` include ops that were redirected but not yet
removed; `dce` removes them, so the final duplicate count is 0.

| pass | F | M | edges | dup | dead | wide | vars |
|---|---:|---:|---:|---:|---:|---:|---:|
| start | 137,836 | 15,510 | 253,169 | 11,747 | 7 | 478 | 24,063 |
| fold | 137,836 | 15,546 | 253,164 | 12,099 | 307 | 478 | 24,063 |
| +simplify | 137,836 | 15,546 | 253,164 | 12,099 | 307 | 478 | 24,063 |
| +cse | 137,836 | 21,338 | 253,164 | (39,095 pending) | (39,273 pending) | 478 | 24,063 |
| +alias | 137,836 | 21,338 | 253,164 | (39,095 pending) | (39,273 pending) | 478 | 24,063 |
| +dce (final) | 98,475 | 16,672 | 184,355 | 0 | 6 | 280 | 23,013 |

`fold` already reaches the fixpoint of the algebraic engine, so `simplify`
finds nothing further; the two passes share one implementation
(`gen/opt/simplify.py`) and are registered separately so the pipeline command
stays `fold,simplify,cse,alias,dce`.

M rises across CSE by construction: merging k single-use copies of one
expression into a k-use representative turns k fanout-1 values into one
fanout-k value, which M counts as materialized. The runtime trade is still
good (one evaluation instead of k). M is dominated by the fixed 2,750
regs/mems/inputs/outputs/sinks plus 13,922 multi-use pure values.

After DCE: mux 26,466, slice 15,667, eq 14,360, zext 12,304, add 8,112,
and 6,945, or 3,950, not 2,039, var 2,713, reg_next 2,707.

## Final artifact

```sh
python3 -m gen.opt.run_opt --ir out/stage0.ir.json \
    --out out/opt/npc.ir.json --passes fold,simplify,cse,alias,dce \
    --census-out out/n1/after.json
python3 ir/validate.py out/opt/npc.ir.json
```

- `out/opt/npc.ir.json`: 98,475 ops, 23,013 vars, 20,290 drivers,
  12,761,420 bytes, sha256
  `c3ac11c2ed6d8b1a2607e8f35127b5e6bfad491ca545f56228dd1f41ba7c5933`.
- `IR-OK`: every top output has a driver and every reg has exactly one
  `reg_next` (both checked by `ir/validate.py`).
- Codegen sanity (not compiled, not run): `gen.codegen` on the optimized IR
  produces 3,368 groups (avg 29.05, max 35), real cross-group edges 51,786
  (from 67,650; grouping itself is N3), and a 9.19 MB `model.cpp` versus
  12.44 MB for the Stage 0 model.

## Correctness evidence

- `python3 tests/run_all.py`: **PASS**, 13 fixtures off/on, dormant hold,
  unsupported abort.
- `python3 tests/diff/run_diff.py --no-g1-g2`: **PASSED 13/13**.
- `python3 tests/opt/run_opt_tests.py --npc out/stage0.ir.json`: **PASS**,
  all fixtures plus the NPC IR. For each IR it compares, before/after the
  pass pipeline, every top output per cycle, stdout/stderr side effects,
  final register state and final memory contents on two 40-cycle traces
  (seeds 1 and 2; reset held for the first 2 cycles, then periodic input
  changes). `tests/opt/fixtures/narrow_slice.ir.json` covers narrow
  slice-of-slice and slice-of-shl/zext/sext cases.
- The same comparison directly between `out/stage0.ir.json` and the saved
  `out/opt/npc.ir.json`: **PASS**.
- Optimized fixtures (alu, bits, mem, wide_65, wide_1017, dormant) compiled
  and ran through `gen/run_synth.py`: all PASS, each invocation bounded by
  `flock -w 180` + `timeout --kill-after=5s 90s`.

## Fixes made along the way

- `gen/opt/simplify.py`: slice(slice) now rewrites only when the outer slice
  fits inside the inner slice width (`lsb + width <= inner.width`), yields
  const 0 when `lsb >= inner.width`, and otherwise leaves the op alone.
  slice(shl) adds the `c < src.width` guard (const 0 when the shift already
  zeroes the operand); slice(shr) has the symmetric const-0 case. Same class
  of "bits past the operand width are zero" audit applied to slice(zext) and
  slice(sext).
- Top outputs are roots. Some outputs are driven by ops without `dst`
  (3 `var`, 1 `slice` in the NPC IR). `gen/opt/util.py::rebuild` now preserves
  existing non-`dst` driver entries, and DCE/CSE/simplify/alias never remove
  or merge a top-output driver op. Dropping a non-top wire var that lost its
  driver is safe: wire vars are only referenced by their driver op, and
  `rebuild(drop_unused_vars=True)` removes them at the end (1,050 dropped).
- Skeleton bug fixes needed to run at all: `gen/opt/pipeline.py` imported
  optional modules relative to `__name__` (`gen.opt.pipeline`) instead of
  `__package__` (`gen.opt`), so no pass ever registered; `gen/opt/census.py`
  emitted mixed int/str `fanout_hist` keys that crash `json.dump`.

## Blockers / next step

- F 98,475 with N1 passes only. The <40k stretch needs N2's `patterns` and
  `bits` (slice(mux) 12,807, zext(slice) 11,867, eq(const) 14,037 remain);
  the pipeline is ready for them to slot in as
  `fold,simplify,cse,patterns,bits,alias,dce`.
- 280 wide ops remain (39 above 128 bits) for N2's bit-level pass.
- A second full pass sequence saves only 236 more ops (98,475 -> 98,239), so
  no fixpoint loop was added to the deliverable command.
