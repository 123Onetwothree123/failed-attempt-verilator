# P3 expression/bit-level/wide census and result

Date: 2026-12-05. Worktree `/home/abc/gsim-sv-proto-p3`, branch `p3-expr`,
base `793067e`. Frozen inputs: EIR sha `6da3283d...`, groups g320 sha
`c152102b...` (unchanged).

## Recommendation

**Do not merge the expression-algebra pass.** The only candidate class that
removes more than 1% of active ops (`slice(mux)` pushdown) removes 8.44% of
measured A but makes the full NPC **4.07% slower** (6.347 s vs 6.099 s,
isolated CPU 4, 3 interleaved rounds). It is kept in `gen/eir/opt.py` behind
the opt-in `--passes algebra` flag (default off) for reproducibility.

No other candidate removes a measurable number of *C++-visible* operations;
they are either already folded by GCC or exist in the low single digits. The
wide-lane share is below 1% of wall, and GCC 16's C++ front end rejects
`unsigned _BitInt(N)`, so the `_BitInt` backend cannot be built for this
C++17 model.

## Method

`bench/p3_census.py` scans every materialized tree and sink of the frozen EIR
and reports sites, tree ops before/after, host group, width class and fan-out.
Active weights use P1 per-group entry probabilities when a P1 activity file is
available; none was published while the census ran, so it uses the uniform
fraction measured by the baseline profile (103.7 active / 518 groups = 0.200).
The estimate is validated against the measured profile: 0.200 x 126,536 tree
ops = 25,307 vs measured A = 25,082 (0.9% error).

The algebra candidate was applied to a copy of the frozen EIR with
`--passes algebra`, which simplifies trees in place and preserves node ids, so
the frozen g320 group artifact remains valid. This isolates algebra from
grouping/CSE/inlining.

## Census (frozen EIR, uniform active weight)

| candidate | sites | static tree ops removed | active-weight removed | % A | verdict |
|---|---:|---:|---:|---:|---|
| `slice(mux(...))` pushdown | 7,880 | 15,801 (12.49% of tree ops) | 3,160 | 12.49% | implemented, **wall loss, rejected** |
| `slice(mux(...))` where the local tree shrinks | 15,718 of 7,880 sites (recursive) | 15,801 | 3,160 | 12.49% | same rule |
| `mux(c, a, mux(c, b, d))` same-cond | 26,199 | 333 (existing `mux_nest`) | 66.6 | 0.26% | below 1%, skip |
| `mux(c, const, const)` | 7,955 | 0 | 0 | 0 | ternary already optimal |
| `mux` with one constant arm | 28,317 | 0 | 0 | 0 | no removable op |
| `mux` arm equals condition | 2 | 0 | 0 | 0 | not of the `mux(c,c,0)` form |
| `eq/ne(x, const)`, x = zext/slice/concat/replicate | 235 (226 slice, 9 concat) | 0 | 0 | 0 | no shrink; `x` is never zext/replicate |
| `zext(slice(x))` | 11,888 | 0 | 0 | 0 | generated C++ is already one mask |
| `sext(slice(x))` | 0 | 0 | 0 | 0 | none |
| `and/or/xor(x, const)` | 202 (139 and, 63 or) | 0 | 0 | 0 | all non-trivial masks |
| compare with differently sized operands | 0 | 0 | 0 | 0 | all 29,326 eq/ne operands are equal width |
| eq differing only above compared width | 0 | 0 | 0 | 0 | no zext/zext or zext/leaf pairs |

All static counts were recomputed from the rewritten tree size at each site;
the `slice(mux)` row is the global delta of the real pass (F 129,256 -> 113,455,
tree ops 126,536 -> 110,735), not a sum of overlapping local deltas.

## Why `slice(mux)` loses despite -8.44% A

The rewrite is exact: `(mux(c,a,b) >> lsb) & mask == mux(c, (a>>lsb)&mask,
(b>>lsb)&mask)`. It is applied only when the rebuilt subtree is smaller, and
on the NPC it fires 23,463 times. Measured effects:

| metric | baseline | algebra | change |
|---|---:|---:|---:|
| F (tree instances) | 129,256 | 113,455 | -12.3% |
| M | 9,324 | 9,324 | 0 |
| measured A ops/cycle | 25,082.2 | 22,964.9 | **-8.44%** |
| G checked / active | 194.7 / 103.7 | 194.7 / 103.7 | 0 |
| model source B | 8,365,868 | 7,135,787 | -14.7% |
| `.text` B | 1,410,415 | 1,450,351 | **+2.83%** |
| max RSS KiB | 136,468 | 136,444 | -0.02% |
| compile ms | 60,296 | 58,747 | -2.6% |
| full wall s (median, CPU4) | 6.099 | 6.347 | **+4.07%** |

The removed ops are precisely the cheap ones the lead's cost caveat named:
`zext`/`slice`/narrow `eq` and select trees that GCC already contracts. After
pushdown the surviving select arms carry a second shift/mask, and the
narrowed selects stop GCC from sharing the post-select shift; `.text` grows
2.8% even though the source shrinks 14.7%. This is a direct confirmation that
static or active op count alone is not a wall proxy for this code.

Correctness (both binaries, full image): UART 513 B sha
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, code 0, 1,510,403 cycles.
200k prefix: 80 B sha `1d40202d...`.

### Isolated A/B (CPU 4, `flock`, 3 interleaved rounds)

| simulator | wall median s | min/max s | user median s | wall/user | `.text` B | check |
|---|---:|---:|---:|---:|---:|---|
| baseline (frozen EIR) | 6.099 | 6.077/6.205 | 6.047 | 1.009 | 1,410,415 | ok, 1.00x |
| algebra prototype | 6.347 | 6.301/6.395 | 6.293 | 1.009 | 1,450,351 | ok, 0.96x |
| GSIM (context) | 2.957 | 2.931/2.962 | 2.749 | 1.076 | — | ok, 2.06x |

`pgrep` confirmed no other NPC/Verilator/GSIM run before the round;
`bench/results/stage3/p3/ab-algebra-cpu4/` has the raw rounds.

## Wide lanes

EIR width classes: nodes 9,257 / 55 / 6 for `<=64` / `65-128` / `>128`
(max 1,017 bits, three `MDUInstQueue.io_HeadData` nodes); op results 126,102 /
268 / 33. 117 op instances touch a `>128` value: slice 83, shl 19, mux 5,
concat 5, zext 4, sar 1. The `65-128` class already uses native `__int128`.

Dynamic instrumentation of the baseline model (200k prefix) counts the
`L >= 3` helpers per simulated cycle:

| helper | calls/cycle |
|---|---:|
| `gs_w_shr_const` | 5.07 |
| `gs_w_shl` | 4.28 |
| `gs_w_mask` | 20.7 |
| `gs_w_zero` | 14.8 |
| `gs_w_from64` | 9.5 |
| `gs_w_or` | 0.17 |

Microbenchmark of the same helpers (CPU4, 1.3 ns/call for the 1-lane-consumed
`shr_const<16>`, 0.2-0.25 ns for mask/zero) puts the wide helper share at
**< 1% of the 3.92 us/cycle wall**. A direct probe replacing 64 of the 82
`gs_to_u64(gs_w_mask(gs_w_shr_const(...)))` slice chains with a one-lane
extractor changed the 200k wall by < 1% — GCC already dead-store-eliminates
the unused lanes.

`unsigned _BitInt(N)` is available in GCC 16.2.1's **C** front end
(`gcc -std=c23`) but the **C++** front end rejects it under `-std=c++17` and
`-std=c++23` (`error: typedef '_BitInt' is initialized`). The EIR model is
C++17, so a `_BitInt` backend would require a language/compiler switch, and
the wide share does not justify it anyway. No helper/type change was made.
The 14 EIR codegen fixtures still build and pass.

## Changes in this branch

- `gen/eir/opt.py`: opt-in `--passes algebra` with the `slice(mux)` rule;
  `optimize(algebra=False)` default. `--passes all` and `--passes simplify`
  never enable it. No default behavior change.
- `bench/p3_census.py`: reproducible candidate/wide census.
- `tests/eir_opt/test_opt.py`: algebra equivalence (fixtures + E1, 2 seeds)
  and determinism tests; 19/19 pass.
- `tests/eir_opt/eir_ref.py`: fixed hard-coded `/home/abc/gsim-sv-proto-s2e3`
  import root; tests now use this worktree's `gen` (the old path silently
  shadowed `opt.py`).
- 14/14 `tests/eir_codegen/run_tests.py --e1-fixtures` pass.

Raw data: `bench/results/stage3/p3/` (`census.json`, `measurements.json`,
`ab-algebra-cpu4/`, profile logs, `wide/`).

## Reproduce

```sh
cd /home/abc/gsim-sv-proto-p3
python3 bench/p3_census.py --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json \
    --out bench/results/stage3/p3/census.json
python3 -m gen.eir.opt --eir out/eir/npc.eir.json \
    --out out/eir/npc.p3-algebra.eir.json --passes algebra --no-c
python3 -m gen.eir.codegen --eir out/eir/npc.p3-algebra.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage3/p3/model_alg --dirty-regs
flock /home/abc/gsim-probe/build.lock g++ -O3 -std=c++17 \
    -I out/stage3/p3/model_alg out/stage3/p3/model_alg/model.cpp \
    bench/npc_main.cpp -o out/stage3/p3/npc_alg
```

Next steps for the lead: none from P3. If the main line needs active-work
reduction, it must come from P1/P2's per-node activation, not from more local
algebra; static-op wins on this workload are misleading.
