# E1 STATUS: EIR schema + builder

Branch: `e1-eir` (worktree `/home/abc/gsim-sv-proto-s2e1`).
Owner: E1. Updated: 2026-12-05.

## State

Milestone A is committed.  The frozen contract is synced to s2lead `c774475` in `docs/EIR.md` and
extended only with builder/flatten/census implementation details (sections
10-12).  `schema.py`, `build.py`, `flatten.py`, `census.py`, and
`tests/eir/run_tests.py` are implemented.  Fixture EIRs and the full NPC EIR
are materialized.

Milestone B is green: fixture build -> flatten -> `gen/interp.py`
cycle-by-cycle equivalence passes for all 13 fixtures under policies
`none`/`cheap`/`cost` and caps 8/16/64, and the NPC 2,000-cycle prefix trace
comparison passes (`EXIT=0`).

## Artifacts

- NPC EIR: `/home/abc/gsim-sv-proto-s2e1/out/eir/npc.eir.json`
- NPC census: `/home/abc/gsim-sv-proto-s2e1/out/eir/census.json`
- Fixture EIRs: `/home/abc/gsim-sv-proto-s2e1/out/eir/fixtures/*.eir.json`
- Policy sweep: `/home/abc/gsim-sv-proto-s2e1/out/eir/sweep.json`
- Parameter sweep: `/home/abc/gsim-sv-proto-s2e1/out/eir/sweep2.json`
- NPC prefix evidence: `/home/abc/gsim-sv-proto-s2e1/out/eir/npc-prefix-2000.json`
- NPC prefix log: `/home/abc/gsim-sv-proto-s2e1/out/eir/npc-prefix-2000.log`

Exact NPC command:

```sh
python3 -m gen.eir.build \
    --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
    --out out/eir/npc.eir.json --policy cost
```

Builder defaults: `--max-expr-ops 64`, cost budget 6, cost fanout cap 8.
The NPC EIR has `M=9324`, `M_comb=6601`, `M_state=2717`, `R=2707`,
`M_sink=6`, `F=126536`, `extra_inline_instances=34118`,
`synthetic_outputs=3`, `cap_promoted=362`.

## NPC policy sweep

`M` is nodes + sinks; `C`/`C_state` use the census contiguous fallback
(cap 35, not E3 grouping).  All runs use the frozen N1 IR.

| policy | cap | M | M_comb | M_state | R | M_sink | F | extra | G | C | C_state |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| none | 64 | 16844 | 14121 | 2717 | 2707 | 6 | 92418 | 0 | 481 | 35613 | 8257 |
| cheap | 64 | 14434 | 11711 | 2717 | 2707 | 6 | 96136 | 3718 | 413 | 34803 | 9037 |
| **cost** | **64** | **9324** | **6601** | **2717** | **2707** | **6** | **126536** | **34118** | **267** | **46484** | **10464** |
| cost | 16 | 15877 | 13154 | 2717 | 2707 | 6 | 126412 | 33994 | 454 | 48453 | 11160 |
| cost | 32 | 9686 | 6963 | 2717 | 2707 | 6 | 126468 | 34050 | 277 | 46426 | 10612 |
| cost | 128 | 9172 | 6449 | 2717 | 2707 | 6 | 126532 | 34114 | 262 | 46590 | 10355 |

`cost`/64 reaches the Gate 1 IR size target (`M <= 12000`, target ~10000) but
inflates `F` by 31% over `none` because multi-use cheap values are recomputed.
E3 should decide whether that F/A trade is worth it; the artifact can be
rebuilt with `--policy none` or a different cost budget without touching the
schema or flattener.

## Parameter sweep 2 (builder Pareto)

Command family:

```sh
python3 -m gen.eir.build --ir <npc-n1> --out <eir> --policy cost \
    --cost-budget B --cost-max-fanout MF
python3 -m gen.eir.build --ir <npc-n1> --out <eir> --policy cheap \
    --cheap-max-fanout MF --cheap-max-size MS
```

Full table: `out/eir/sweep2.json`.  Selected rows:

| policy | params | M | M_comb | F | extra | max tree ops |
|---|---|---:|---:|---:|---:|---:|
| none | - | 16844 | 14121 | 92418 | 0 | 64 |
| cheap | fanout=3, size=2 | 14434 | 11711 | 96136 | 3718 | 64 |
| cost | budget=2, fanout=8 | 14487 | 11764 | 95787 | 3369 | 64 |
| cost | budget=4, fanout=8 | 13772 | 11049 | 98775 | 6357 | 64 |
| cost | budget=6, fanout=2 | 10612 | 7889 | 120815 | 28397 | 64 |
| cheap | fanout=2, size=8 | 10564 | 7841 | 121429 | 29011 | 64 |
| cost | budget=6, fanout=3 | 9980 | 7257 | 122854 | 30436 | 64 |
| cost | budget=6, fanout=4 | 9738 | 7015 | 124026 | 31608 | 64 |
| **cost** | **budget=6, fanout=8 (default)** | **9324** | **6601** | **126536** | **34118** | **64** |

Recommended Pareto candidates with `M <= 11500` and the lowest `F`:

1. `cost`, `--cost-budget 6 --cost-max-fanout 2`: `M=10612`, `F=120815`,
   `extra=28397`.  Lowest F of the three and comfortable margin under 12k.
2. `cheap`, `--cheap-max-fanout 2 --cheap-max-size 8`: `M=10564`, `F=121429`,
   `extra=29011`.  Nearly identical, but a different op-selection shape.
3. `cost`, `--cost-budget 6 --cost-max-fanout 3`: `M=9980`, `F=122854`,
   `extra=30436`.  Hits the ~10k target with a modest F increase over (1).

The committed `out/eir/npc.eir.json` remains the default `cost`/6/fanout-8
milestone artifact (`M=9324`, `F=126536`, `extra=34118`).  The builder exposes
the sweep parameters on the CLI for E3.

### Measurement artifacts for E2

| artifact | policy | M | M_comb | F | extra | G | C |
|---|---|---:|---:|---:|---:|---:|---:|
| `out/eir/npc.b2f2.eir.json` | cost b=2 f=2 | 14954 | 12231 | 94769 | 2351 | 427 | 35007 |
| `out/eir/npc.b3f2.eir.json` | cost b=3 f=2 | 14784 | 12061 | 95338 | 2920 | 423 | 35214 |
| `out/eir/npc.b4f2.eir.json` | cost b=4 f=2 | 14688 | 11965 | 95789 | 3371 | 420 | 35465 |
| `out/eir/npc.b4f3.eir.json` | cost b=4 f=3 | 14101 | 11378 | 97379 | 4961 | 403 | 34888 |
| `out/eir/npc.b6f2.eir.json` | cost b=6 f=2 | 10612 | 7889 | 120815 | 28397 | 303 | 47642 |
| `out/eir/npc.b6f3.eir.json` | cost b=6 f=3 | 9980 | 7257 | 122854 | 30436 | 285 | 47929 |

All six flatten to a valid v1 IR (`ir/validate.py` green) and are recorded in
`sweep2.json` under `artifacts`.  They are above 12k `M` by design; they trade
node count for a much lower `F` so E2 can measure wall/A.

## Fixture table (policy cost, cap 64)

| fixture | F | M | M_comb | R | flat ops |
|---|---:|---:|---:|---:|---:|
| alu | 3 | 6 | 1 | 0 | 8 |
| bits | 9 | 13 | 9 | 0 | 13 |
| dormant | 19 | 6 | 2 | 0 | 29 |
| mem | 1 | 8 | 2 | 0 | 10 |
| reg_reset | 2 | 5 | 1 | 1 | 9 |
| side_effect | 3 | 7 | 1 | 0 | 10 |
| signed | 4 | 8 | 4 | 0 | 8 |
| simple | 5 | 6 | 1 | 1 | 12 |
| wide_1017 | 23 | 34 | 23 | 1 | 38 |
| wide_128 | 23 | 34 | 23 | 1 | 38 |
| wide_129 | 23 | 34 | 23 | 1 | 38 |
| wide_65 | 23 | 34 | 23 | 1 | 38 |
| wide_71 | 23 | 34 | 23 | 1 | 38 |

## Equivalence

Command:

```sh
python3 tests/eir/run_tests.py --write
```

Result: `PASS 13 fixtures`.  For every fixture, each of `none`/`cheap`/`cost`
and `--max-expr-ops {8,16,64}` is built, schema-validated, flattened, lowered
through `ir/validate.py` + `gen/opt/util.py`, and compared cycle-by-cycle
against the original v1 IR using `gen/interp.py` for 32 deterministic cycles
(top outputs, registers, memories, side-effect text, finish flag).  The suite
also covers dirty negatives (bad ids, cycles, bad refs, missing state/reg
nodes, bad reg expr, bad memory, duplicate state/driver nodes, sink errors,
output mismatch) and build determinism.

NPC prefix command:

```sh
python3 tests/eir/run_tests.py \
    --npc /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
    --npc-cycles 2000 --quiet
```

Result: `EXIT=0`, log `out/eir/npc-prefix-2000.log`, evidence
`out/eir/npc-prefix-2000.json`.  The run builds the default `cost`/6/fanout-8
EIR, flattens it to a valid v1 IR, and compares both IRs cycle-by-cycle for
2,000 cycles: all top outputs, all 2,707 registers, all 6 memories, side-effect
text, and the finish flag.  EIR sha256
`6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3`.

## Notes / open items

- `bits` has nine independent top outputs, each driven by a distinct op.  The
  contract forces one materialized `comb` node per harness-visible driver, so
  its `M_comb` is 9, not 1.  The suite asserts `alu M_comb == 1`, checks that
  all nine `bits` outputs have drivers, and asserts `bits M_comb == 9` (the
  number of distinct output drivers).  Flagged for the lead; no contract change
  made.
- `F=126536` for NPC (`cost`) is the static primitive-instance count after
  multi-use recomputation.  E2/E3 should measure `A` before freezing `cost`;
  `none`/`cheap` are one flag away.
- `C=46484` with the census contiguous fallback is not the E3 grouping result;
  it is reported only so E3 has a deterministic baseline.

## Next

1. Re-check the `bits` M_comb note with the lead (no code change pending).
2. Keep `out/eir/*` regenerated only with the exact commands above.
3. E2/E3 consume `out/eir/npc.eir.json` and the measurement artifacts; E1 has
   no blocking work left.
