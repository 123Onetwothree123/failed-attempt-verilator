# S4-D status: op-class-weighted inline/extract boundary

Date: 2026-12-05. Worker: S4-D. Worktree `/home/abc/gsim-sv-proto-s4cost`,
branch `s4-cost`, base master `47c82eb`.

## State

**NEGATIVE RESULT. Stop rule applied: best isolated full-image change is
-0.15% (a 0.15% slowdown), below the 2% gate.** The weighted policy
(`expcost`) is opt-in and default-off; the default `cost` build remains
byte-identical to the frozen EIR. No candidate is merged into `s4-lead`.

The weighted model does what it was asked to do: the default-budget candidate
cuts profile A by 1.46% (25,081.9 -> 24,715.6 executed ops/cycle) but is
slightly slower, because the removed instances are mostly cheap `mux`/`eq`
recomputation and the extra materialized nodes add fields/activation. Lowering
the budget extracts the cheap cones too and loses catastrophically (candidate
46-48% slower), reproducing Stage 2's `none` result.

## Frozen input check

```sh
mkdir -p out/stage1
cp /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json out/stage1/
python3 -m gen.eir.build --ir out/stage1/npc-n1.ir.json \
    --out /tmp/opencode/s4d_cost2.eir.json --policy cost
cmp /tmp/opencode/s4d_cost2.eir.json \
    /home/abc/gsim-sv-proto/out/eir/npc.eir.json
```

`sha256 6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3`,
`cmp` clean. Stage 1 IR sha `c3ac11c2ed6d8b1a2607e8f35127b5e6bfad491ca545f56228dd1f41ba7c5933`.

## Policy

`gen/eir/build.py`: new `expcost` policy, flags `--expcost-budget` (default 6)
and `--expcost-scale` (default 1). Cone weights: mux/eq/slice/zext/and/or/not
and all other ops 1, `lt/le/gt/ge/ne` 2, `add/sub/shl/shr/sar` 4, `mul` 8,
`div/mod` 16. `scale` multiplies the excess over 1. Decision:
`(uses - 1) * weighted_size <= expcost_budget` under the existing fanout 8 and
max-tree 64 limits. `cost` is untouched; its params/`stats` are unchanged.

## Commands

```sh
python3 -m gen.eir.build --ir out/stage1/npc-n1.ir.json \
    --out out/stage4/s4cost/exp-b6.eir.json --policy expcost \
    --expcost-budget 6 --expcost-scale 1
python3 -m gen.eir.group --eir out/stage4/s4cost/exp-b6.eir.json \
    --out out/stage4/s4cost/exp-b6.groups.g320.json --cap 35 --cap-ops 320
python3 -m gen.eir.codegen --eir out/stage4/s4cost/exp-b6.eir.json \
    --groups out/stage4/s4cost/exp-b6.groups.g320.json --cap 320 \
    --out out/stage4/s4cost/model-b6 --dirty-regs
flock /home/abc/gsim-probe/build.lock -c \
    'taskset -c 6 g++ -O3 -std=c++17 -I out/stage4/s4cost/model-b6 \
     out/stage4/s4cost/model-b6/model.cpp bench/npc_main.cpp \
     -o out/stage4/s4cost/npc-b6'
python3 bench/s4_ab.py \
    --baseline /home/abc/gsim-sv-proto-s4lead/out/stage4/base/npc \
    --candidate out/stage4/s4cost/npc-b6 --rounds 3 --cpu 6 \
    --out bench/results/stage4/s4cost/ab
```

`bench/s4_ab.py` is the lead copy with one harness fix: it takes the build
lock once for the whole trial instead of wrapping each process. Other S4
workers were compiling/running on core 6, and per-process locking charged
lock-wait to `wall` (first screen showed `isolated=false`; those runs were
discarded). Correctness ran under the same lock.

## Counts

`root` = materialized node roots; `inline` = recomputed instances.
Baseline is the frozen `cost` EIR.

| build | M | F | extra inline | add root/inline | sub root/inline | mul | shift root/inline | cmp root/inline | groups/cut | .text |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cost (frozen) | 9,324 | 126,536 | 34,118 | 3,955 / 4,235 | 18 / 181 | 5 / 10 | 42 / 195 | 5 / 664 | 518 / 23,092 | 1,463,248 |
| expcost b6 (default) | 9,378 | 126,248 | 33,830 | 3,973 / 4,149 | 25 / 153 | 5 / 10 | 50 / 145 | 19 / 573 | 518 / 23,063 | 1,463,472 |
| expcost b4 | 13,831 | 98,554 | 6,136 | 3,981 / 4,134 | 27 / 146 | 5 / 10 | 60 / 123 | 23 / 526 | 495 / 23,540 | 1,475,744 |
| expcost b3 | 14,127 | 97,071 | 4,653 | 3,984 / 4,128 | 33 / 134 | 5 / 10 | 61 / 121 | 25 / 514 | 497 / 23,556 | 1,473,210 |

`.text` is the non-profile `-O3` binary from `size`. b6 `.text` +224 B
(+0.015%), b4 +12,496 B (+0.85%), b3 +9,962 B (+0.68%). b6 model source
8,346,416 B vs frozen 8,365,868 B; max RSS 136,332 KiB vs 136,304 KiB.
Compile CPU: b6 59.0 s user, b4 55.4 s, b3 55.1 s.

## Wall / A

Full NPC, 3-round interleaved, core 6, lock held for the trial
(`bench/results/stage4/s4cost/ab/ab.json`, `all_ok=true`, `isolated=true`):

| binary | median s | min/max s | ratio | wall/user |
|---|---:|---:|---:|---:|
| baseline | 6.1043 | 6.1034 / 6.1096 | 1.0000 | 1.00 |
| expcost b6 | 6.1172 | 6.1089 / 6.1191 | 0.9984 | 1.00 |

b6 is 0.15% slower; isolated effect well below the 2% gate.

Budget variants (1 isolated round each, same A/B harness):

| variant | baseline s | candidate s | speedup |
|---|---:|---:|---:|
| b4 | 6.0977 | 8.9224 | 0.6834 |
| b3 | 6.1415 | 9.0981 | 0.6750 |

Profile build of b6 (`--profile`, full image): A = 24,715.6 ops/cycle vs P1
baseline 25,081.9 (-1.46%); G = 200.19 checked / 103.15 active vs 194.74 /
103.7. The 1.46% A reduction did not convert to wall, matching Stage 3's
"A is not a wall proxy" result.

## Correctness

All candidates: 200k prefix 80 B sha
`1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`;
full 513 B sha
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`;
`HIT GOOD TRAP`, pc `0x80003aa6`, cycles 1,510,403, instructions 415,168.

`python3 tests/eir/run_tests.py --quiet` -> 13 fixtures PASS (expcost added to
the fixture policy loop).

## Raw data

- `bench/results/stage4/s4cost/ab/` and `ab.log` (b6 3-round A/B).
- `bench/results/stage4/s4cost/screen2-b4/`, `screen2-b3/` (1-round variants;
  `screen-*` contended runs removed).
- `bench/results/stage4/s4cost/logs/` (prefix/full stdout, b6 prefix UART).
- EIR/group/model/binary artifacts: `out/stage4/s4cost/` (gitignored).

## Next steps

- Leave `expcost` default-off; do not merge an S4-D codegen change into
  `s4-lead`.
- If the weighted boundary is revisited, the only untried form is an
  expensive-op-only fanout cap that leaves every all-cheap cone identical to
  `cost`. The b4/b3 result says the node/activation cost of extracting
  thousands of cheap cones dominates by ~45%, so the expected value is low.
