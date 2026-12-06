# P19 report: a synthetic design suite for MT and RepCut

Date: 2026-12-06. Branch `p19`, worktree `/home/abc/gsim-sv-proto-p19`,
base P18 `3a1f501`. State: complete; suite gate passed.

## 0. Answer

The MT execution model is effective exactly when three conditions hold at once:
enough work per cycle to amortize the per-cycle barrier, no live cross-slice
cut, and a partition that does not split a sequential unit.  The suite separates
the three:

- **Effective (T=4 >= 1.5x):** A independent banks **2.78x**, B cold-config
  RepCut shape **2.20x**, D loosely coupled cores **2.23x** (and their
  replicated variants 2.18x / 2.30x).
- **Ineffective:** C balanced pipeline with a live stage cut **0.69x** (0.45x at
  T=8) and F bursty wavefront **1.21x** (1.08x at T=8).

The boundary is not "wavefront vs banks".  It is:

1. **Work per cycle.**  With the measured ~0.8 us fixed cost at T=4, a design
   needs about **1.85 us of T=1 work per cycle** to reach 1.5x and about
   **3.1 us** to reach 2x.  A (7.76 us) clears both; B/D/F (3.8-4.0 us) sit
   between.
2. **Live cut depth.**  C has perfect work balance (busiest slice exactly 0.25
   at T=4) and only 3 cross fields, yet scales 0.69x because every stage
   boundary changes every cycle and the stages form a serial chain across
   slices.  B has 8 cross fields and 48 cross pairs at T=4, but the fields are
   cold (0.10% of cycles), and scales 2.20x.  Static edge count is not the
   limit; cross *activity* and dependency depth are.
3. **State/group size and burstiness.**  F is 26.5% active, its busiest slice
   carries 0.299 of the cycle (p90 0.334) against an ideal 0.25, and its fixed
   MT cost is **2.19 us/cycle** because it has 640 groups and 192 registers.
   The work imbalance alone would allow about 2x; the fixed cost reduces it to
   1.21x.
4. **Independent units.**  D is 2.23x at T=4 but 1.25x at T=8 because eight
   slices must split four sequential cores; the split creates 6 live cross
   fields and a 1.6-2.3k static-op spread.  T beyond the number of independent
   units is harmful.

RepCut is not the missing piece.  On B replication is free (+0.34% static ops,
8 fields / 48 pairs -> 0) and changes nothing: 2.18x vs 2.20x.  The spatial
runtime already absorbs cold cross fields, so B is a *spatial* sweet spot, not
a RepCut one.  On D replication removes the 10%-live bus field and gains 3%
(2.30x vs 2.23x at T=4); at T=8 the split cuts remain (7 fields) and the gain
stays 3%.  C would need a 4.5x replication at P=8, above the 3x no-go.

## 1. Suite design and generation

`bench/p19/gen_design.py` emits EIR directly.  Every design has only
`clock`/`reset` inputs, deterministic internal activity, 32-bit state, groups of
at most 192 primitive ops that never cross a design unit, and owner maps for
T=2/4/8.  The group builder and owner-map allocator are shared; the design
functions differ only in graph shape.

| id | shape | static ops | groups | cross fields at T=4 | activity |
|---|---|---:|---:|---:|---|
| A | 32 independent 1024-level banks (reuses `bench/mt/synth/gen_synth.py`) | 40,960 | 32 | 0 | all banks every cycle |
| B | 8 x 512-level chains, 8 config buses shared by every partition, config period 1000 | 16,419 | 98 | 8 (48 pairs) | chains 98.1%, buses 0.10% |
| Brc | B with the config cone replicated in every partition | 16,475 | 97 | 0 | 100% |
| C | 8-stage pipeline, stage i reads stage i-1 in the same cycle, 256 levels x 8 ops | 16,384 | 96 | 3 | 100% |
| D | 4 x 512-level cores, one shared bus broadcast, update every 10 cycles | 16,392 | 94 | 1 (3 pairs) | cores 96.6%, bus 10.0% |
| Drc | D with the bus cone replicated in every core | 16,395 | 93 | 0 | 97.2% |
| F | 64 independent cones, 96 levels x 16 ops, per-cone LFSR gate | 98,752 | 640 | 0 | 26.5% mean |

Groups are chunked unit-locally; the owner map places whole units on slices
with a contiguous min-max partition, and only splits a unit when T exceeds the
number of units (D at T=8).  `Brc`/`Drc` are the RepCut prototypes: the boundary
cone is recomputed in each consumer partition from shared register state, so no
combinational value crosses a slice; the existing MT runtime supplies the
per-cycle barrier, and bit-identical output is the validation.

The F gate is a per-cone 32-bit LFSR; `gate = ((lfsr >> 8) & 63) < 4` gives a
6.3% output-change rate and 26.5% active ops because a pulse keeps the hold
register and the first chain stage busy for more than one cycle.  A shared
`h` register freezes the chain input when the gate is low, so an idle cone does
no chain work.

## 2. Matrix

Full table and raw JSON: `P19-MATRIX.md`,
`bench/results/p19/{A,B,Brc,C,D,Drc,F}.json`.  Speedup is median wall vs T=1,
100k cycles, 3 interleaved rounds.

| design | T=1 wall s | T=2 | T=4 | T=8 | cross fields T=4 | cross act | act | busy4 | busy4 p90 | busy8 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 0.7760 | 1.75x | **2.78x** | 3.02x | 0 | 0.00% | 100% | 0.250 | 0.250 | 0.125 |
| B | 0.4027 | 1.62x | **2.20x** | 2.25x | 8 | 0.10% | 98.1% | 0.254 | 0.254 | 0.127 |
| Brc | 0.4040 | 1.57x | 2.18x | 2.23x | 0 | 0.10% | 100% | 0.251 | 0.251 | 0.126 |
| C | 0.4085 | 0.87x | **0.69x** | 0.45x | 3 | 100% | 100% | 0.250 | 0.250 | 0.125 |
| D | 0.4049 | 1.63x | **2.23x** | 1.25x | 1 | 10.0% | 96.6% | 0.259 | 0.259 | 0.146 |
| Drc | 0.4070 | 1.65x | 2.30x | 1.29x | 0 | 10.0% | 97.2% | 0.257 | 0.257 | 0.145 |
| F | 0.3792 | 1.09x | **1.21x** | 1.08x | 0 | 0.00% | 26.5% | 0.299 | 0.334 | 0.178 |

`cross act` is the fraction of cycles the named observer output changed
(`cfg_bus*`, stage outputs, `bus_bus`).  `busy4` is the per-cycle
`max slice work / total work` from P16-style group masks; ideal is 1/T.

The fixed-cost decomposition at T=4 (`T4 wall - T1 wall/4`) is 0.85 us (A),
0.83 us (B), 0.80 us (D), **2.19 us (F)** and **4.91 us (C)**.  A/B/D are the
barrier floor; F pays for 640 groups and 192 registers; C pays for the live cut.
The total CPU work at T=4 over T=1 is 1.4x (A), 1.8x (B/D), 3.3x (F), 5.8x (C),
so the losses are real work, not scheduling noise.

## 3. RepCut on B and D

| design | F static | cross fields T=4 | cross pairs T=4 | T=2 | T=4 | T=8 |
|---|---:|---:|---:|---:|---:|---:|
| B spatial | 16,419 | 8 | 48 | 1.62x | 2.20x | 2.25x |
| Brc replicated | 16,475 (+0.34%) | 0 | 0 | 1.57x | 2.18x | 2.23x |
| D spatial | 16,392 | 1 | 3 | 1.63x | 2.23x | 1.25x |
| Drc replicated | 16,395 (+0.02%) | 0 | 0 | 1.65x | 2.30x | 1.29x |

All four are bit-identical to their T=1 (B/Brc checksum `5d804c94`, D/Drc
`f3174a00`).

- **B is a spatial sweet spot, not a RepCut one.**  The config buses change
  0.10% of cycles, so the spatial runtime pays almost nothing for 48 cross
  pairs.  Removing them entirely (Brc) is within noise and slightly worse
  because the replicas add work to the critical path.  This contradicts the
  prediction that B would need RepCut; the measured cost of cold cross traffic
  is already zero.
- **D gains exactly the live part.**  The bus field changes every 10 cycles and
  is read by all cores; replicating it in each core removes 3 cross pairs and
  gives 3.2% at T=4.  At T=8 the owner map splits each core in half and creates
  7 new live cuts inside the chains; boundary replication does not cover them,
  so the gain stays 3.5% instead of growing.
- **C is a RepCut no-go analytically.**  A full RepCut of an 8-stage chain must
  replicate stages 0..s into partition s: total static work is 36 stage-units
  for 8 stages, a **4.5x** replication factor at P=8, above the 3x gate.  A
  P=2 split would still replicate at least 1.5x and would not help because the
  cut is live every cycle.
- **F has no cross fields.**  RepCut is identical to the spatial partition; its
  problem is temporal (26.5% activity, 0.30 busiest share, 2.19 us fixed cost).

The honest summary: RepCut reduces a cost that the wavefront runtime already
handles well when cross activity is low, and cannot remove the cost that makes
C fail without replicating whole upstream chains.  The measured RepCut gain is
3% on D and 0% on B.

## 4. Boundary conclusion

**MT is effective for bank-like, cold-cut, coarse-unit designs with at least
~2 us of T=1 work per cycle.**  A, B, D clear it; B's 8 cold fields are
irrelevant.  **MT is ineffective for (a) a balanced pipeline whose cut is live
every cycle (C), (b) a bursty/state-heavy wavefront (F, and by extension NPC),
and (c) any partition that splits a sequential unit (D at T=8).**

The three regressions are additive, which is why NPC (2,707 registers, 795
groups, 2,189-3,695 cross fields, bursty activity) is 0.78x: it has the F
state/group cost, the C live-cut cost, and burst cycles at once.  The 32-bank
A is the opposite corner.  B/D show that *cold* cross edges are not a problem,
so a design does not need RepCut merely because it has many partition-boundary
edges.

Practical boundary numbers from this suite:

- T=4 barrier floor ~0.8 us: 1.5x needs >= 1.85 us/cycle, 2x needs >= 3.1 us.
- T=8 floor ~1.5 us: even A's 7.76 us/cycle gives 3.02x; B's 4.03 us gives
  2.25x.  More than ~3x at T=8 needs both more work and more units than T.
- A live cut costs roughly 0.6-1.2 us per serialized stage boundary per cycle
  (C: 3 boundaries at T=4 -> 4.91 us fixed; 7 at T=8 -> 0.45x).
- Splitting one sequential unit costs more than adding a slice: D T=4 2.23x ->
  T=8 1.25x.

## 5. Method, correctness, memory

- Builds: `flock build.lock`, `memguard.sh 8`, one at a time, cores 3,4.
  Runs: `flock bench.lock`, `memguard.sh 6`, one at a time, cores
  14/20/21/22 for T=1/2/4 and 14,20,21,22,16,19,3,4 for T=8.  The host is
  shared with other agents; each timed point waits for idle cores and retries
  if a core is >25% busy or `wall/user >= 1.15`.  Recorded `busy_max` was 0-5%
  on the accepted runs.
- 100,000 cycles, 3 interleaved rounds, median wall.  Verification is a
  separate untimed run with an FNV-1a hash of every output on every cycle.
  Every design is bit-identical across T=1/2/4/8; the timed checksums and
  finals also agree across T.  A matches the P18 bank checksum
  `000000000f9e4800`.
- Peak RSS over the suite: **168.3 MB**.  Minimum available memory observed:
  **7.7 GB** (redline 6 GB).  Generated model directories are removed after
  the binaries are built; IR, owner maps, binaries and result JSON are kept.
- Cycle masks are a measurement-only codegen option (`--cycle-masks`,
  `P19M` format) added to `gen/eir/codegen.py`; it is off by default and the
  timed models are generated without it.  `bench/p19/run_suite.py` builds,
  verifies, times and analyzes; `bench/p19/report.py` writes the matrix.

## 6. Reproduce

```sh
python3 bench/p19/run_suite.py --designs A B Brc C D Drc F \
    --threads 1 2 4 8 --cycles 100000 --mask-cycles 100000 --rounds 3
python3 bench/p19/report.py
```

Generated IR and binaries stay under `out/p19/` (gitignored); results are in
`bench/results/p19/` and `P19-MATRIX.md`.

## 7. Artifacts and branch

- `P19-PROGRAM.md`, `P19-REPORT.md`, `P19-MATRIX.md`, `STATUS.md`.
- `bench/p19/gen_design.py` (suite), `run_suite.py` (build/verify/time/masks),
  `p19_main.cpp` (driver with per-output change counters), `report.py`.
- `bench/results/p19/*.json` (raw runs, verification, masks, cross stats).
- `gen/eir/codegen.py`: measurement-only `--cycle-masks`.
- Branch `p19`, base `3a1f501`; commit `fc28695` (pushed to
  `origin/p19`).
