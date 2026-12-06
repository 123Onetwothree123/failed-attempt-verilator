# Stage 4 program: exhausting the single-thread lever set

Date: 2026-12-05. Owner: S4 lead. Base: master `47c82eb` (Stage 3 close;
Stage 2 code freeze `129fcea`). Lead worktree `/home/abc/gsim-sv-proto-s4lead`,
branch `s4-lead`.

Status: program definition plus the mandatory S4-A / S4-C read-only census.
No MT work, no change to the default Stage 2 codegen or the EIR contract, no
change to Verilator, and no PRs. Every candidate must stay bit-identical on the
full NPC image and byte-identical on the 200k UART prefix.

## 1. Goal and gate

Full NPC `microbench-riscv64gc-npc.bin`: 1,510,403 cycles, UART 513 B sha256
`0a299bbf...`, checksum `201d82f4a3363350`, halt PC `0x80003aa6`, code 0.

| build | wall | vs Verilator | source |
|---|---:|---:|---|
| Verilator (Stage 3 A/B) | 13.098 s | 1.00x | Stage 3 gate |
| GSIM (Stage 3 A/B) | 2.973 s | 4.41x | Stage 3 gate |
| Stage 2 frozen plain `-O3` | 6.144 s | 2.132x | Stage 3 gate |

- **Cumulative gate:** plain `-O3` <= 5.84 s (>= 5% over Stage 2) and T=1
  bit-identical, with no regression in the T=1 golden checks.
- **Per-item gate:** stop an item when its isolated full-image effect is < 2%.
- **Program stop:** if all four items are < 2% cumulative, write the
  "single-thread frontier reached" conclusion and hand off to MT.

The A metric is the profile primitive-op count per active group. Stage 3
proved A is not a wall proxy: only reducing expensive executed ops can move
wall. We therefore report A, phase share, and wall for each item, and accept a
win only on isolated 3-round wall.

## 2. Frozen inputs and measurement protocol

Frozen EIR `out/eir/npc.eir.json` sha256 `6da3283d...`; groups
`out/eir/npc.groups.g320.json` sha256 `c152102b...`. Copy, do not rebuild.

- Every build `-j2` under `flock /home/abc/gsim-probe/build.lock`; one
  benchmark at a time; `free -g` before a step and stop below 6 GB available.
- S4 workers use core 6 or 7. Any A/B run must be exclusive: `pgrep` for
  `npc`/`verilator`/`gsim` and require `wall/user < 1.15`; discard and re-run
  otherwise.
- Correctness first: 200k prefix exact, then full NPC golden checks, then a
  3-round interleaved A/B against the Stage 2 baseline binary.
- Report median and min/max wall, A, G, phase split, `.text`, RSS, model
  source bytes, and compile CPU.
- A reproducible > 2% regression with no explanation is discarded. An item
  with < 2% effect is recorded as a negative result and not merged.
- Code style: zero logic comments; only the license header, lint/format
  directives, and required public `///` API docs.

## 3. Read-only census (done before choosing an implementation order)

Census script: `bench/stage4_census.py`; raw JSON
`bench/results/stage4/census.json`. Profile inputs are P1's
`full.nodes.csv` / `full.groups.csv` / `full.summary.json`
(`p1-profile@477677b`): 1,514,230 steps, executed A = 20,513.8 ops/cycle,
25,081.9 at the static profile definition.

### 3.1 S4-A reset: upper bound from the active profile is 1.05% of A

The EIR represents the register reset as a root select
`mux(reset_node, const0, next_value)` on 1,917 of 2,707 regs (the only reset
signal; 785 other root muxes are enables/next-state logic, not reset). Every
mux op executes when its reg is evaluated.

| quantity | value |
|---|---:|
| regs | 2,707 |
| reset root-mux regs | 1,917 |
| reset input nodes | 1 (`reset`, id 6) |
| reset mux static ops | 1,917 |
| static ops | 129,117 |
| reset share of static ops | 1.49% |
| **reset mux active ops/cycle** | **215.1** |
| **reset share of executed A** | **1.05%** |
| reg evals/cycle | 425.4 |

Only 425 regs evaluate per cycle on average, so the 1,917 static reset muxes
turn into 215 active select ops/cycle. Moving the reset check to the end of
the cycle can remove at most that many cheap select ops plus one reset-field
load per reg; the released arm is already a constant. The A upper bound is
1.05%, and mux selects are cheap, so wall is below that. **S4-A is NO-GO on
the profile bound** (< 2%). A measurement-only build is still run to record
the isolated wall number and close the item; it must not be merged.

### 3.2 S4-C bit-level activation: narrow reads exist, but no clean split

Static used-bit dataflow over every consumer tree, per group:

| quantity | value |
|---|---:|
| state values | 2,770 |
| width <= 8 / 9-16 / 17-32 / 33-64 / 65-128 / >128 | 1,610 / 80 / 382 / 639 / 4 / 2 |
| state > 32 bit with a narrow consumer group | 73 / 645 |
| state > 16 bit with pairwise-disjoint consumer masks | **0** |
| groups with a narrow (> 32 bit) state read | 57 of 518 |
| static ops of those groups | 13,703 (10.6%) |
| executed A of those groups | 4,799.6 ops/cycle (23.4%) |
| narrow edges over fields that ever change | 24 |
| naive edge-miss upper bound | 729.1 ops/cycle (3.55% of A) |
| added XOR/AND check cost | 5.7 ops/cycle |

The 23.4% static figure is not usable. The narrow reads are concentrated in
groups that read 5-147 other state fields, so one unchanged bit range almost
never skips a whole group. The one clean case is `pmpcfgReg_0/1` (eight
disjoint 2-bit fields feeding eight separate ~175-op groups) and
`mcountinhibit`; those values have **0 changes over the full image**
(`full.nodes.csv` `changes = 0`). The changing wide fields (`PCReg`,
`BitsReg_Instruction`, pipeline PCs, ALUResult) feed groups with 33-147 state
inputs. The 3.55% naive bound therefore collapses to near zero skip events,
before paying the per-edge checks. **S4-C is NO-GO on the census.** A
measurement-only edge-miss counter confirms it on the full image; no
production split is implemented.

### 3.3 S4-B activation: batching is already the implementation

`_activate_lines` already groups successor targets by active word: the
current word is OR-ed into the in-hand `f`, and each other word gets one
`active_[w] |= mask`. The frozen model has 4,332 field comparisons, 9,305
field->group activation edges, 968 activation OR statements, 2,730 fields with
one active word and 1,270 with two; only 6 fields reach nine or more words.
"One if+branch per successor" is therefore not the current shape; the only
remaining S4-B lever is branchless change propagation.

Executed field activity from P1: 1,080.1 field evals/cycle, 146.8 changes/cycle
(13.6% change rate). By evaluated field, 83.5% of evaluations have a change
rate below 0.3, so the `if (_n != field)` branch is mostly not-taken and
predictable. A branchless form adds an unconditional store and a masked OR to
every one of those evaluations. S4-B is still measured (two forms: masked-OR
propagation and an 8-word pending-mask flush) because it is the only item with
a plausible 2-5%; the prediction is a small win or a small loss.

### 3.4 S4-D op-class cost model: little expensive work to rescue

EIR tree op instances (126,536 F):

| class | instances | note |
|---|---:|---|
| mux | 39,320 | cheap select |
| eq | 29,248 | cheap compare, mostly address/decode |
| slice / zext | 17,116 / 12,463 | cheap, GCC folds |
| and / or / not | 8,949 / 4,830 / 2,928 | cheap |
| add | 8,190 | only genuinely arithmetic mass |
| cmp lt/le/gt/ge/ne | 669 | cheap |
| shift shl/shr/sar | 237 | rare |
| mul | 15 | rare |
| div/mod | 0 | absent |

The current policy (`budget 6`, `fanout 8`) produced 34,118 extra inline
instances. Comparing the Stage 1 IR op totals with the EIR tree-instance totals
isolates where that recomputation actually lands:

| class | Stage 1 IR | EIR instances | recomputed | share of F |
|---|---:|---:|---:|---:|
| eq | 14,360 | 29,248 | 14,888 | 11.77% |
| mux | 26,466 | 39,320 | 12,854 | 10.16% |
| and | 6,945 | 8,949 | 2,004 | 1.58% |
| slice | 15,667 | 17,116 | 1,449 | 1.15% |
| not / or | 2,039 / 3,950 | 2,928 / 4,830 | 889 / 880 | 1.40% |
| redor / concat / zext / redand | | | 253 / 219 / 159 / 155 | 0.62% |
| **add** | 8,112 | 8,190 | **78** | 0.06% |
| gt / shl / sub / lt / xor / ne / ge | | | 98 / 49 / 32 / 29 / 28 / 16 / 16 | 0.21% |
| mul / sar / neg | 15 / 21 / 4 | 15 / 21 / 4 | **0** | 0.00% |

96.3% of all recomputation is `eq`/`mux`/`and`/`slice`/`not`/`or`; the entire
expensive-op recomputation (`add`, `sub`, `mul`, shift, ordered compare) is
about 324 instances, 0.26% of F. The current policy already extracts expensive
ops; the inlined mass is cheap. Selective re-extraction cannot reduce expensive
work because there is almost none left to rescue. Stage 2 already showed that
full materialization (`none`) loses. S4-D is still run as a targeted
op-class-weighted model to record the number, but the census prediction is
**< 2%, almost certainly no-go**.

## 4. Implementation order and owners

Census says A/C are no-go and B/D are the only possible wins, so:

1. **S4-B first** (`s4-act`): implement and measure branchless/batched
   activation on top of the frozen model. This is the gate for a real Stage 4
   win.
2. **S4-D second** (`s4-cost`): op-class-calibrated inline/extract boundary,
   starting only if B produces a usable harness/patch shape.
3. **S4-A measurement** (`s4-reset`): opt-in reset-slow-path measurement
   build; report the isolated wall and close the item.
4. **S4-C measurement** (`s4-bits`): instrumentation-only edge-miss counter
   on the full image; report and close the item.

A and C are measurement-only and cannot become product code. B and D are
opt-in codegen changes; only a >= 2% isolated win is merged into `s4-lead`,
and only a cumulative >= 5% passes the Stage 4 gate.

## 5. Workflow contracts

Each worker owns one worktree/branch, writes `STATUS.md` with state, commands,
tables, and raw log paths, commits and pushes its own branch, and never edits
another worktree. Raw results go under
`bench/results/stage4/<workflow>/`. A worker that finds its item below the 2%
gate stops and writes the negative result rather than forcing a patch.

## 6. Reporting

Lead delivers: (1) S4-A upper bound and go/no-go, (2) S4-B/C/D wall, A, and
phase share, (3) cumulative result with 3 isolated A/B rounds, code size and
RSS, (4) branches/commits and the effective/ineffective lever list. Final
`STAGE4-REPORT.md` on `s4-lead`, merged into master only after the gate
decision.
