# P19 program: a synthetic design suite for MT and RepCut

Date: 2026-12-06. Branch `p19`, worktree `/home/abc/gsim-sv-proto-p19`,
base P18 `3a1f501`.

## Goal

Decide *which kinds of designs* the wavefront/barrier MT model and
RepCut-style replication can exploit.  The existing evidence is two points:
NPC scales 0.78x, the 32-bank synthetic 2.85x at T=4.  A design suite spans the
space between them so the boundary is measured, not inferred.

The gate is a suite that generates, compiles and runs, plus T=4 scaling for at
least five designs, plus a RepCut prototype on the two designs where replication
is predicted to pay (B and D).  Correctness is bit-identical outputs on every
cycle across T.

## Designs

All designs are synthetic EIR emitted directly by `bench/p19/gen_design.py`.
Each has only `clock`/`reset` top inputs, one 32-bit state register per chain,
and deterministic internal activity (no external stimulus).  Groups are chunked
at 192 primitive ops inside a design unit, so a unit is never spread over two
slices for T <= number of units.

| id | shape | partitions / cross edges | activity |
|---|---|---|---|
| A | independent banks | 32 x 1024 levels, zero cross-bank edges (reuses `bench/mt/synth/gen_synth.py`) | uniform, all banks every cycle |
| B | RepCut sweet spot | 8 x 512-level chains (4 ops/level); 8 shared configuration registers feed every partition; config changes every 1000 cycles | uniform chains; cross fields change 0.1% of cycles |
| C | pipeline chain | 8 stages, stage i reads stage i-1 in the same cycle, 256 levels x 8 ops per stage | wavefront, every stage active every cycle; 7 cross fields change every cycle |
| D | loosely coupled cores | 4 x 512-level chains sharing one bus register; one core writes the bus every 10 cycles | uniform chains; cross field changes every 10 cycles |
| E | NPC | the shipped 1,514,230-cycle image | bursty wavefront (P16: 21,494 active ops/cycle, p99 94k) |
| F | wavefront synthetic | 64 independent cones, 96 levels x 16 ops; per-cone LFSR gate; zero cross fields | 26.5% active ops, 6.3% per-cone output changes per cycle |

Design B is the RepCut case: static work is balanced, cross edges are many
(8 buses x 8 partitions), but cross *activity* is rare because the shared
configuration is stable.  Design C is the opposite: balanced, but every
partition boundary changes every cycle.  D is in between (cross traffic every
10 cycles).  F has no cross-partition combinational edges but NPC's temporal
activity distribution.

## Measurement matrix

For every design: EIR + g192 groups, a single-thread model, and MT owner maps
for T=2/4/8, all bit-identical.

| design | T=1 wall | spatial T=2/4/8 | RepCut T=2/4/8 | cross cut edges C | cross fields changed/cycle | busiest slice share |
|---|---:|---:|---:|---:|---:|---:|

- `cross cut edges C` is the census count of comb producer/consumer edges whose
  groups differ.
- `cross fields changed/cycle` is measured from dedicated observer outputs
  (`cfg_bus*` in B, stage boundaries in C, `bus_bus` in D) with an untimed
  `--changes` run; for F it is 0 by construction.
- `busiest slice share` is measured from P16-style per-cycle group masks:
  for each cycle, work per slice = sum of ops of active groups owned by that
  slice; report mean and p90 of `max_p work_p / sum_p work_p`, plus static
  `max slice ops / total ops`.

## RepCut prototype

On B and D, replicate the boundary values each slice needs and synchronize once
per cycle.  The prototype is a measurement model: a per-slice copy of the
producer cone, a register double buffer, and a changed-register bitmap.  It must
produce bit-identical outputs and is timed against T=1.  If the replicated work
plus barrier does not beat the spatial partition, the result is negative.

Prediction from the suite: B should beat its spatial partition (cross traffic
disappears for 999 of 1000 cycles); D should improve but keep a 10% traffic
floor; C should not (the cut is live every cycle and replication cascades).

## Protocol

- Worktree only.  One build at a time under `flock /home/abc/gsim-probe/build.lock`,
  one benchmark at a time under `flock /home/abc/gsim-probe/bench.lock`.
- Memory: builds run under `/home/abc/gsim-probe/memguard.sh 8 -- ...`, runs
  under `memguard.sh 6 -- ...`; `make` is `-j2`.  Stop if available < 6 GB.
- T=1 timing on core 14; T=2/4 uses 14,20,21,22 and T=8 adds 16,19,3,4.
  The host is shared, so every timed point waits for idle cores and retries on
  contention.  Every run records wall/user; `wall/user >= 1.15` is discarded.
- 3 interleaved rounds per point, median wall, 100,000 cycles.
- Generated model directories are deleted after the binaries are built; source,
  IR, owner maps, JSON results and binaries are kept.

## Deliverables

`P19-REPORT.md`: suite design and generation, the matrix, RepCut on B/D, the
boundary conclusion, branch/commit, peak RSS and minimum available memory.

## Outcome

Measured 2026-12-06; see `P19-REPORT.md`.  The predicted RepCut benefit on B did
not appear: B's cold config fields cost nothing in the spatial runtime, and
replicating them is neutral.  The two clear negatives are the live-cut pipeline
C (0.69x at T=4) and the bursty, state-heavy wavefront F (1.21x); A/B/D scale
2.2-2.8x.  D's RepCut replica gains 3% (2.30x vs 2.23x).
