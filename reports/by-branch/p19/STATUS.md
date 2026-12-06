# P19 status

Date: 2026-12-06. Branch `p19`, worktree `/home/abc/gsim-sv-proto-p19`,
base P18 `3a1f501`, commits `fc28695`, `491a6be` (pushed to `origin/p19`).

## State: complete; suite gate passed

Seven points were built and measured at T=1/2/4/8 (A, B, Brc, C, D, Drc, F),
100k cycles, 3 interleaved rounds.  All are bit-identical across T.  T=4
speedups: A 2.78x, B 2.20x, Brc 2.18x, C 0.69x, D 2.23x, Drc 2.30x, F 1.21x.
The two negatives are the live-cut pipeline C and the bursty/state-heavy
wavefront F; RepCut on B is neutral (2.18x vs 2.20x) and on D gains 3%
(2.30x vs 2.23x).

## Item ledger

| item | result | action |
|---|---|---|
| suite generation | `gen_design.py` emits A/B/Brc/C/D/Drc/F EIR + g192 groups + owner maps | shipped |
| single-thread models | all seven build and verify | shipped |
| MT T=2/4/8 | A/B/D clear 1.5x at T=4; C/F do not | measured |
| RepCut B | +0.34% static, 8 fields -> 0, no gain (2.18x vs 2.20x) | negative |
| RepCut D | +0.02% static, 1 field -> 0, +3% at T=4 (2.30x vs 2.23x) | small positive |
| C RepCut | 8-stage chain needs 4.5x replication at P=8, above the 3x gate | no prototype |
| cycle masks | measurement-only `--cycle-masks`; busiest slice 0.25-0.30, F p90 0.334 | shipped |

## Artifacts

- `P19-PROGRAM.md`, `P19-REPORT.md`, `P19-MATRIX.md`.
- `bench/p19/gen_design.py`, `run_suite.py`, `p19_main.cpp`, `report.py`.
- `bench/results/p19/*.json` (raw runs, verification, masks, cross stats).
- `gen/eir/codegen.py`: `--cycle-masks` measurement option (default off).
- Generated IR/binaries under `out/p19/` (gitignored).

## Memory

Peak RSS 168.3 MB; minimum available 7.7 GB.  Builds under
`memguard.sh 8` + `build.lock`, runs under `memguard.sh 6` + `bench.lock`,
one at a time, `-j2` where make is used.

## Next

The RepCut question is answered for this suite: it only pays for live cross
fields that the spatial runtime cannot absorb (D, 3%).  A useful follow-up is a
design with high cross activity and a *cheap* boundary (many independent
producers feeding a shared consumer) where replication is below 1.5x and the
spatial cut is hot; C is the opposite (expensive cascade).  F can be pushed
toward NPC's 2,707-register shape to measure the fixed-cost curve directly.
