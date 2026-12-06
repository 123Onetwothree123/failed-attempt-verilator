# S4-A: synchronous-reset slow path (measurement only)

Date: 2026-12-05. Worktree `/home/abc/gsim-sv-proto-s4reset`, branch
`s4-reset`, base master `47c82eb`. Owner: S4-A worker.

**State: closed, NO-GO.** The item is an opt-in codegen measurement
(`--reset-slowpath-measure`, default off), not a product feature. The
pre-registered active-profile bound is 1.05% of executed A; the isolated
full-image wall came out 1.70% in the primary 3-round A/B and 2.07% in a
repeat, so the lever sits on the 2% gate. The structural saving is only the
1,917 root reset selects, and the item is measurement-only by program
definition; it stays opt-in/default-off and is not merged.

## Implementation

`gen/eir/codegen.py`:

- `_index_reset_slowpath` finds the `reset` input and every reg whose
  next-state root is `mux(reset_node, const, value)`; 1,917 of 2,707 regs.
- The fast path emits the `value` arm; the root select and the reset read are
  not emitted. Activation edges are still derived from the EIR, so reset
  changes still activate the same groups.
- `commit()` gains a reset slow path after the normal reg commit loop (dirty
  and non-dirty): when the reset input is asserted it writes each reg's mux
  init constant and activates the reg's reader groups with the same
  `active_` encodings as the normal commit (compare-then-write, so activation
  matches the change-based reference).
- `--profile` op weights subtract the removed root select, so the instrumented
  A is the emitted op count.
- Default output is byte-identical: `model.cpp`, `model.h`, and `stats.json`
  compare equal to the frozen `--dirty-regs` build, and the generated base
  binary is byte-identical to the lead baseline binary.

## Commands

```sh
cp /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
   /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json out/eir/
# sha256 6da3283db3164f872afa6ad1eaae71fccb898a3193a61eba73f9a34de71df5d3
#         c152102bf3b211d2bc515e19a34a24af32067bd8bc8850fad40d5598e9132eed

python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage4/s4reset/base/model --dirty-regs
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --dirty-regs --reset-slowpath-measure \
    --out out/stage4/s4reset/cand/model
# profile pair: same with --profile

flock /home/abc/gsim-probe/build.lock -c \
    'taskset -c 6 g++ -O3 -std=c++17 \
     -I out/stage4/s4reset/<t>/model \
     out/stage4/s4reset/<t>/model/model.cpp bench/npc_main.cpp \
     -o out/stage4/s4reset/<t>/npc'

python3 bench/s4_ab.py \
    --baseline /home/abc/gsim-sv-proto-s4lead/out/stage4/base/npc \
    --candidate out/stage4/s4reset/cand/npc --rounds 3 --cpu 6 \
    --out bench/results/stage4/s4reset/ab
```

## Correctness

| check | base | candidate |
|---|---|---|
| 200k prefix UART | 80 B `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274` | same |
| full image UART | 513 B `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e` | same |
| halt | GOOD TRAP pc `0x80003aa6`, 1,510,403 cycles, 415,168 instr | same |
| exit code | 0 | 0 |

An ad-hoc fixture check (not committed) compiled the five EIR fixtures
`reg_reset`, `simple`, `mem`, `bits`, `alu` with the flag and ran 120 cycles
with reset asserted at cycles 0 and 60; stdout/stderr and every output/reg
value matched the reference interpreter exactly, with and without the flag.

Generated base and candidate binaries: base sha256
`9f762bbac96db1b250ff0efd259178d7adaf16d08bf43335e6c323810c006963`
(identical to the lead baseline), candidate
`90785d442788453099923df698407d3713dd71dfddda04b1fad398d81e5a4081`.

## Isolated full-image A/B

All runs on core 6 under the build lock, `wall/user <= 1.007`; both
`all_ok=true` and `isolated=true`.

| run | base median (min-max) | cand median (min-max) | speedup | gain |
|---|---:|---:|---:|---:|
| primary `ab/` | 6.1689 s (6.1345-6.1830) | 6.0640 s (5.9511-6.0805) | 1.0173x | 1.70% |
| repeat `ab-confirm/` | 5.8917 s (5.8625-5.9392) | 5.7696 s (5.7513-5.7952) | 1.0212x | 2.07% |
| 6 clean pairs, median | | | 1.0203x | 1.99% |

Per-round gains: 2.99, 1.70, 1.66, 2.07, 1.91, 2.42%. One further repeat
(`ab-confirm2`) was discarded when a second worker held the build lock.
The spread is real: the effect straddles the 2% gate, and the primary
pre-registered 3-round number is below it.

## Instrumented A (200k prefix, profile build, not for wall)

| build | ops evaluated | steps | A (ops/cycle) |
|---|---:|---:|---:|
| base profile | 4,612,959,603 | 200,000 | 23,064.8 |
| cand profile | 4,548,328,347 | 200,000 | 22,741.6 |
| delta | -64,631,256 | | **-323.2 (-1.40%)** |

The full-image active-profile bound from P1 is unchanged: 215.1 reset-mux
ops/cycle of 20,513.8 executed A = 1.05%. The candidate profile is 4.1%
*higher* A at 10k steps because reset-high commits briefly write the fast-path
value before the slow path overwrites it; the transient is settled before any
post-edge settle and leaves no state change, by 100k the net is already
negative, and full-image UART/trap/cycles are exact.

## Size and RSS

| build | `.text` B | model.cpp B | model.h B | stats.json B | max RSS KiB |
|---|---:|---:|---:|---:|---:|
| base | 1,463,248 | 8,365,868 | 4,613 | 825 | 136,344 |
| cand | 1,425,376 | 8,553,001 | 4,613 | 825 | 136,420 |
| delta | -37,872 (-2.59%) | +187,133 (+2.24%) | 0 | 0 | +76 |

`.text` shrinks because 1,917 selects leave the hot settle bodies; the cold
slow path is data-heavy in source but mostly never executed. Single `g++ -O3`
profile builds took 59.0 s (base) and 57.8 s (cand) wall on core 6.

## Raw logs

- `bench/results/stage4/s4reset/ab/ab.json`, `r*-base.uart`, `r*-cand.uart`
- `bench/results/stage4/s4reset/ab-confirm/ab.json` (same files)
- `bench/results/stage4/s4reset/ab-confirm2/` and `logs/ab-confirm2.log`
  (discarded: lock contention, `isolated=false`)
- `bench/results/stage4/s4reset/logs/ab.log`, `ab-confirm.log`
- `bench/results/stage4/s4reset/logs/{base,cand}.{stdout,stderr,uart}`
- `bench/results/stage4/s4reset/logs/{base,cand}.prefix.{stdout,stderr,uart}`
- `bench/results/stage4/s4reset/logs/{base,cand}_profile.{stdout,stderr,uart}`
- `bench/results/stage4/s4reset/logs/{base,cand}_p{10000,100000}.stderr`

Binaries/models are under `out/stage4/s4reset/` (gitignored).

## Conclusion and next steps

- Verdict: **NO-GO.** 1.70% primary isolated gain (< 2%), 1.99% over the six
  clean paired rounds, with the active-profile bound at 1.05% of A.
- Keep `--reset-slowpath-measure` opt-in and default-off; no production code,
  no merge into `s4-lead`.
- If the boundary must be resolved, re-measure on a fully idle host with more
  interleaved rounds; otherwise close S4-A and rely on the profile bound.
