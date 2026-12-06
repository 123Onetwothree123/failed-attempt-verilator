# P3 status - expression/bit-level/wide census

Worktree `/home/abc/gsim-sv-proto-p3`, branch `p3-expr`, base `793067e`.
Updated: 2026-12-05 (complete).

## State

**Done, negative result. Do not merge the algebra pass.** The only rewrite
removing >= 1% of active ops (`slice(mux)` pushdown) removes 8.44% of measured
A but is 4.07% slower on the full NPC in an isolated CPU-4 3-round A/B. It is
kept behind `--passes algebra`, default off. Wide lanes are < 1% of wall and
GCC 16's C++ front end rejects `_BitInt`, so no wide changes.

Frozen inputs match: EIR sha `6da3283d...`, groups g320 sha `c152102b...`.

## Key numbers

| item | value |
|---|---:|
| candidate sites / applications | 7,880 / 23,463 |
| F before -> after | 129,256 -> 113,455 (-12.3%) |
| tree ops before -> after | 126,536 -> 110,735 (-12.49%) |
| measured A before -> after | 25,082.2 -> 22,964.9 (-8.44%) |
| model source B | 8,365,868 -> 7,135,787 |
| `.text` B | 1,410,415 -> 1,450,351 (+2.83%) |
| max RSS KiB | 136,468 -> 136,444 |
| compile ms | 60,296 -> 58,747 |
| full wall s, CPU4, 3 rounds | 6.099 -> 6.347 (**+4.07%**) |
| wall/user (baseline/proto) | 1.009 / 1.009 |
| prefix / full UART sha | `1d40202d...` / `0a299bbf...` (exact) |
| cycles / halt | 1,510,403 / `0x80003aa6`, code 0 |

Census: `mux` same-cond 333 ops (0.26% A), `eq(x,const)` 235 sites (0 ops),
`zext(slice)` 11,888 sites (0 C++ ops; GCC mask), `mux(cc)` 7,955 (0),
const bitops 202 (0), differently-sized compares 0. See `P3-EXPR.md`.

Wide: 6 nodes > 128 bit (max 1,017), 117 wide op instances, 31 groups;
`L>=3` helpers total ~55 calls/cycle at 0.2-1.3 ns each -> < 1% wall. No
`_BitInt` in g++16 C++.

## Tests

- `python3 tests/eir_opt/run_tests.py`: 19/19 PASS (added algebra equivalence
  and determinism).
- `python3 tests/eir_codegen/run_tests.py --e1-fixtures`: 14/14 PASS.
- Full NPC + 200k prefix exact on baseline and algebra binaries.

## Raw data

`bench/results/stage3/p3/`

- `census.json` - candidate/width/wide census.
- `measurements.json` - A/B, F/A, `.text`, RSS, compile, wide.
- `ab-algebra-cpu4/` - isolated 3-round interleaved A/B (baseline, algebra,
  GSIM) with per-round logs.
- `base_prof.log`, `alg_prof.log` - GSIM_PROFILE A/G counts.
- `base.full.log`, `alg.full.log` - full-image correctness logs.
- `wide/` - helper microbenchmark, `_BitInt` availability probe.

## Commands

```sh
python3 bench/p3_census.py --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --out bench/results/stage3/p3/census.json
python3 -m gen.eir.opt --eir out/eir/npc.eir.json \
    --out out/eir/npc.p3-algebra.eir.json --passes algebra --no-c
python3 tests/eir_opt/run_tests.py
python3 tests/eir_codegen/run_tests.py --e1-fixtures
```

Note: `tests/eir_opt/eir_ref.py` previously inserted
`/home/abc/gsim-sv-proto-s2e3` ahead of this tree's `gen` and shadowed
`gen/eir/opt.py`; it now resolves the current worktree.

## Next

None for P3. Expression algebra is not the active-work lever; P1/P2 per-node
activation is. The opt-in rule and census tool are available if the lead wants
to re-check a different grouping or build.
