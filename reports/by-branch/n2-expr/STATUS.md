# N2 status: inline/extract patterns + expression simplification + bit level

Branch: `n2-expr`. Worktree: `/home/abc/gsim-sv-proto-n2`.
State: **first cut complete**. `patterns` and `bits` are registered through
`gen/opt/pipeline.py`; the Stage 0 NPC IR optimizes, validates, codegens and
matches the interpreter.

## Registered passes

| pass | file | what it does |
|---|---|---|
| `patterns` | `gen/opt/patterns.py` | one-hot, eq(concat/or-shl/zext/slice), shift+slice, mux and concat canonicalization |
| `bits` | `gen/opt/bits.py` | used-bits propagation + wide narrowing, concat trimming, identity cleanup |

`patterns` internally runs its rewrites to a 3-round fixpoint. `bits` runs
once (it consumes the widths produced by `patterns`).

## Commands

```sh
python3 -m gen.opt.run_opt --ir out/stage0.ir.json --out out/opt/n2.ir.json \
    --passes patterns,bits
python3 ir/validate.py out/opt/n2.ir.json
python3 -m gen.opt.census --ir out/opt/n2.ir.json --groups
python3 tests/expr/run_tests.py --cycles 12 --npc out/stage0.ir.json
python3 tests/run_all.py
```

`ir/validate.py out/opt/n2.ir.json` -> `IR-OK ... 24063 vars, 137676 ops,
21340 drivers`.

## F / M / C / wide before and after

`out/stage0.ir.json` (137,836 ops) -> `out/opt/n2.ir.json`:

| metric | start | after `patterns` | after `patterns,bits` |
|---|---:|---:|---:|
| F flat ops | 137,836 | 137,854 | **137,676** |
| M materialized nodes | 15,510 | 15,569 | 15,569 |
| edges | 253,169 | 253,928 | 253,750 |
| multi-use values | 15,915 | 16,155 | 16,158 |
| exact duplicate instances | 11,747 | 11,599 | 11,599 |
| dead pure ops | 7 | 52 | 54 |
| C cross-group edges | 67,650 | - | **66,903** |
| groups (cap 35) | 4,698 | - | 4,687 |
| wide ops (>64) | 478 | 476 | **278** |
| very wide ops (>128) | 185 | 184 | **20** |
| max width | 1,017 | 1,017 | 1,017 |

Width histogram (census buckets):

| bucket | start | after |
|---|---:|---:|
| <=1 | 71,526 | 71,399 |
| 2-8 | 49,776 | 49,794 |
| 9-32 | 6,744 | 6,794 |
| 33-64 | 9,312 | 9,411 |
| 65-128 | 293 | 258 |
| >128 | 185 | 20 |

Lane histogram (`ceil(width/64)`, what `GsimWide` would carry):

| lanes | start | after |
|---|---:|---:|
| 1 | 137,358 | 137,398 |
| 2 | 293 | 258 |
| 3 | 170 | 6 |
| 4 | 4 | 3 |
| 16 | 11 | 11 |

All 11 remaining 16-lane ops are the 1017-bit MDU instruction queue
(`var`/`mux`/`concat`/`const`/`reg_next`); no other op is above 4 lanes.
The 20 remaining >128-bit ops are the queue plus genuinely fully-used
235/236-bit and 138-bit values.

## Pass counters (NPC IR)

`patterns`: onehot 28, eq_concat 245, eq_concat_false 330, eq_slice 840,
mux_const_cond 7, mux_nest_same 2, mux_factored 2, concat_merge 214,
concat_single 16, slice_concat 519, full_slice 272.

`bits`: narrowed 197 (194 to <=64 bits, 3 to <=128), const args 160, sliced
args 19, concat trimmed 3. The dominant case is the 160-instance
`slice(shl(1, s), 0, 62)` cone: the 191-bit `shl` becomes 62 bits and the
191-bit `1` constant becomes 62 bits.

## Correctness evidence

- `tests/expr/run_fixtures.py`: every `tests/fixtures/*.ir.json` is optimized
  and traced through `gen.interp` before/after, comparing top outputs each
  cycle, stdout/stderr side effects, register state and memory contents.
  13/13 fixtures PASS.
- `tests/expr/test_patterns.py`: 17 focused differential cases, one per
  rewrite (one-hot incl. out-of-range bit, eq(concat) incl. impossible and
  mixed-const pieces, eq(or-shl), eq(zext) fitting/too-big, eq(slice),
  shift+slice for shl/shr/sar, mux same/const/nested/factored, adjacent-slice
  concat merge, slice(concat) inside and spanning a piece, full slice).
- `tests/expr/test_bits.py`: 10 focused differential cases at 65/71/129/1017
  bits, including low-sliced add/mux/zext/concat, sign-region `sext`, and two
  negative cases where a fully used wide value must keep its width.
- `tests/expr/run_fixtures.py --npc out/stage0.ir.json --cycles 20` with
  seeds 1/2/3: original vs optimized interpreter traces match on the NPC IR.
- `tests/expr/run_fixtures.py --codegen`: all 13 optimized fixtures generate a
  C++ model at cap 35 and match `gen.interp` (40 PASS lines).
- `gen/run_synth.py --ir out/opt/n2.ir.json --cycles 3 --max-supernode 35`:
  the generated C++ model on the optimized NPC IR matches the interpreter
  (`groups=4687 avg=29.21 max=35 cut=0`).
- `python3 tests/run_all.py`: `RESULT PASS failures=0 fixtures=13`.

## Cost model (N3 interface)

`gen/opt/cost.py`:

```python
materialize(op, uses, width_class, same_group=False) -> bool
expr_cost(ir, oid) -> int
```

- `op` is an IR op dict (or object with `op`/`width`), `uses` is a fanout int
  or an iterable of consumer ids, `width_class` is 0 (<=64), 1 (65..128) or 2
  (>128) from `gen.opt.util.width_class` (a raw width >2 is also accepted),
  `same_group` says every consumer is in the producer's supernode.
- Policy: `materialize_cost = cost*uses` vs `extract_cost = cost + 3`.
  No uses -> False. One use -> only a >128-bit expensive op may materialize
  (never a single-use cheap op). Several uses in one group -> materialize only
  when `(op_cost + width_class) * (uses-1) > 3`. Several groups -> True.
- `expr_cost` is the memoized primitive count of the cone rooted at `oid`
  (`const` 0, `var` 1, one per pure op plus its argument costs, wide ops cost
  one extra per width class).

## Notes for the lead

- `gen/opt/pipeline.py` resolves optional pass modules relative to its own
  module name (`gen.opt.pipeline`), so `--passes patterns,bits` cannot find
  them. I did not edit `pipeline.py`; `gen/opt/__init__.py` registers
  `gen.opt.pipeline.patterns` / `.bits` aliases instead. This is harmless once
  pipeline.py is fixed to use `__package__`.
- `out/stage0.ir.json` has 4 `drivers` entries whose op has no `dst` (3 `var`
  ops and 1 `slice`). `util.rebuild` recomputes drivers from `dst` only and
  would silently drop those 4 top-output drivers. `patterns._normalize_drivers`
  materializes explicit `or(x, x)` aliases (or sets `dst` on the slice), so the
  rebuilt IR stays valid. Any pass that rebuilds stage0 needs the same fix.
- Remaining wide ops are mostly genuinely wide (2-lane 65..128-bit arithmetic,
  concats, zexts and constants). Further reduction needs N1's simplification /
  CSE to remove them first; the bit analysis cannot narrow them without
  changing v1 semantics.

## Next step

Merge `origin/n1-reduce` again once N1's `simplify/cse/dce/alias` land, run
`patterns,bits` after them in a fixpoint pipeline, and re-measure F/M/wide.
`origin/n1-reduce` @ `62a6f61` (census only) is already merged here.
