# S4-B status: branchless field change propagation

Date: 2026-12-05. Worker S4-B, worktree `/home/abc/gsim-sv-proto-s4act`,
branch `s4-act`, base `47c82eb`. Frozen EIR/groups copied unchanged from
`/home/abc/gsim-sv-proto/out/eir/` (sha256 `6da3283d...` / `c152102b...`).

## State

**POSITIVE, opt-in only.** `gen/eir/codegen.py` gains
`--activation=branch|maskor|hybrid` (default `branch`). The default emits
byte-identical `model.cpp`/`model.h` to the frozen Stage 2 model; the flag is
off by default and nothing else changes.

- `maskor`: unconditional field store plus
  `uint64_t _t = (_n != _old); f |= mask & (0 - _t);` and
  `active_[w] |= mask & (0 - _t);` for every external word.
- `hybrid`: same branchless form for the in-hand `f` word; the external
  `active_[w]` words stay behind one `if (_t)` per field.
- Class 0 (`uint64_t`), class 1 (`gs_u128`), and `GsimWideT<N>` fields all
  use the same `_n != _old` compare. Activation OR batching per active word
  is unchanged (`_activation_masks` is shared with `_activate_lines`).

Isolated full-image 3-round A/B on core 6: **maskor is 10.4% lower median
wall** than the Stage 2 base (`all_ok=true`, `isolated=true`). The best
variant beats the 2% per-item gate, but the flag stays opt-in/default-off
because only this one image has been measured and the Stage 4 lead decides
what is merged.

## Exact commands

```sh
cd /home/abc/gsim-sv-proto-s4act
cp /home/abc/gsim-sv-proto/out/eir/npc.eir.json /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json out/eir/
sha256sum out/eir/npc.eir.json out/eir/npc.groups.g320.json
# 6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3
# c152102bf3b211d2bc515e19a34a24af32067bd8bc8850fad40d5598e9132eed

python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage4/s4act/base --dirty-regs
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage4/s4act/maskor --dirty-regs --activation=maskor
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage4/s4act/hybrid --dirty-regs --activation=hybrid

cmp out/stage4/s4act/base/model.cpp /home/abc/gsim-sv-proto-s4lead/out/stage4/base/model/model.cpp
cmp out/stage4/s4act/base/model.h /home/abc/gsim-sv-proto-s4lead/out/stage4/base/model/model.h

for v in base maskor hybrid; do
  flock /home/abc/gsim-probe/build.lock -c \
    "taskset -c 6 g++ -O3 -std=c++17 -I out/stage4/s4act/$v \
     out/stage4/s4act/$v/model.cpp bench/npc_main.cpp \
     -o out/stage4/s4act/$v/npc"
done

IMG=/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin
flock /home/abc/gsim-probe/build.lock -c \
  "taskset -c 6 out/stage4/s4act/<v>/npc $IMG 200000 --uart-out bench/results/stage4/s4act/<v>-prefix.uart"
flock /home/abc/gsim-probe/build.lock -c \
  "taskset -c 6 out/stage4/s4act/<v>/npc $IMG --uart-out bench/results/stage4/s4act/<v>-full.uart"

cp /home/abc/gsim-sv-proto-s4lead/bench/s4_ab.py bench/s4_ab.py
python3 bench/s4_ab.py \
    --baseline /home/abc/gsim-sv-proto-s4lead/out/stage4/base/npc \
    --candidate out/stage4/s4act/maskor/npc \
    --rounds 3 --cpu 6 --out bench/results/stage4/s4act/ab
```

`out/` is git-ignored; the base binary built here is byte-identical to
`/home/abc/gsim-sv-proto-s4lead/out/stage4/base/npc`
(sha256 `9f762bba...`).

## Correctness

All builds, 200k prefix and full image:

| build | prefix bytes/sha | full bytes/sha | trap | cycles |
|---|---|---|---|---|
| base | 80 / `1d40202d...` | 513 / `0a299bbf...` | GOOD `0x80003aa6` | 1,510,403 |
| maskor | 80 / `1d40202d...` | 513 / `0a299bbf...` | GOOD `0x80003aa6` | 1,510,403 |
| hybrid | 80 / `1d40202d...` | 513 / `0a299bbf...` | GOOD `0x80003aa6` | 1,510,403 |

Prefix sha256: `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
Full sha256: `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`.

## Isolated A/B (best: maskor vs Stage 2 base)

`bench/results/stage4/s4act/ab/ab.json`, core 6, 3 interleaved rounds,
`all_ok=true`, `isolated=true`.

| round | base wall s (wall/user) | maskor wall s (wall/user) | base/maskor |
|---:|---:|---:|---:|
| 0 | 5.9525 (1.000) | 5.7780 (1.078) | 1.0302 |
| 1 | 6.5056 (1.098) | 5.8261 (1.102) | 1.1166 |
| 2 | 6.5316 (1.096) | 5.9667 (1.109) | 1.0947 |

| metric | base | maskor | delta |
|---|---:|---:|---:|
| median wall s | 6.506 | 5.826 | **-10.4%** |
| min/max wall s | 5.952 / 6.532 | 5.778 / 5.967 | |
| median speedup (per-round base/maskor) | | **1.0947** | |
| A (primitive ops/cycle) | 25,082 | 25,082 | unchanged |
| G checked/active per cycle | 194.7 / 103.7 | 194.7 / 103.7 | unchanged |
| max RSS KiB | 136,348 | 136,396 | +48 |
| `.text` bytes | 1,410,415 | 1,406,383 | -4,032 (-0.29%) |
| model source bytes (`.cpp` + `.h`) | 8,370,481 | 8,769,374 | +4.8% |

A/G are unchanged by construction: the transform changes how a field change
propagates, not which EIR ops are evaluated. No `--profile` build was
needed; the profile counters are structurally identical.

Variant screen, one isolated round, `bench/results/stage4/s4act/screen-hybrid/`:
maskor 5.798 s vs hybrid 5.892 s (maskor 1.6% faster). Hybrid is also
smaller (`.text` 1,396,911 B, model source 8,741,502 B) but slower than
maskor, so maskor is the selected candidate.

Earlier contended attempts were discarded (`isolated=false`, wall/user up to
11.4) as required by the program protocol; they are not part of the result.

## Raw logs

- `bench/results/stage4/s4act/{base,maskor,hybrid}-prefix.{log,uart}`
- `bench/results/stage4/s4act/{base,maskor,hybrid}-full.{log,uart}`
- `bench/results/stage4/s4act/{base,maskor}-rss.{log,uart}` (Python
  `RUSAGE_CHILDREN.ru_maxrss`)
- `bench/results/stage4/s4act/ab/` (final 3-round A/B, `ab.json`, `run.log`)
- `bench/results/stage4/s4act/screen-hybrid/` (one-round maskor vs hybrid)

## Next steps

- Lead decides whether to promote `maskor` for `s4-lead`; the default stays
  `branch` here.
- Re-measure on the 200k prefix and on any second image before making
  `maskor` a default; the gain comes from removing mostly-not-taken
  change branches, so images with a higher field change rate may pay more
  for the unconditional store.
- If promoted, consider the same branchless form for reg-commit activation
  (currently still branchy in `commit()`); it was left out of this item.
