# SYNTH-MT: synthetic independent-bank MT scaling

Status: positive for the MT execution model.  A design built from 32 independent
clocked banks reaches **2.85x at T=4** (target 2.5x) and 3.07x at T=8 with
40,960 primitive ops/cycle, with bit-identical output on every cycle.  The same
design grouped at an op cap of 192 (the "g192" shape) gives 2.83x / 3.15x, and
a 1.5x-larger 1536-level variant gives 3.09x / 4.02x.  The T=8 limit is the
fixed per-cycle synchronization floor, not a scheduling or partitioning failure.

## 1. Question

Earlier stages measured the real NPC and found MT slower than its own T=1.  That
result says something about the NPC's dependency graph; it does not by itself
show whether the wavefront/barrier execution model can exploit parallelism when
parallelism exists.  This benchmark removes the NPC entirely:

- 32 banks with no cross-bank value dependency.
- One group per bank (main) or op-capped groups that never cross a bank
  boundary (g192); a bank is never split across slices.
- Contiguous owner maps, so every slice owns whole banks.
- Equal work per bank, so any shortfall is synchronization, not imbalance.

The design is synthetic on purpose.  It is not a performance claim about any
real workload.

## 2. Design

`bench/mt/synth/gen_synth.py` emits the EIR directly.

| property | value |
|---|---|
| banks | 32 |
| levels per bank | 1024 (main), 1536 (auxiliary) |
| bank state | one 32-bit register, init 0 |
| per level | `xor(prev, K)` or `add(prev, K)`; every 4th level adds a second constant |
| primitive ops/cycle | 40,960 (1024 levels), 61,440 (1536 levels) |
| top outputs | one 32-bit output per bank |
| shared inputs | `clock`, `reset`; neither is read by the logic |
| cross-bank edges | none |
| groups (main) | one per bank: 32 groups |
| groups (g192) | op cap 192 at bank boundaries: 224 groups, 192 intra-slice cut edges |
| owner maps | contiguous bank ranges: T=2 -> 16/16, T=4 -> 8/8/8/8, T=8 -> 4 per slice |
| EIR nodes | 32,802 (1024 levels), 49,186 (1536 levels) |

Node order per bank is the comb nodes followed by the bank's reg node.  A comb
node may read the reg as state regardless of id; the reg next-state tree reads
the chain tail, which has a smaller id, so the EIR ordering rules hold.

The generated model reports `cross_fields = 0` and `cross_pairs = 0` for every
T and both groupings: there is no inbox traffic between slices.  The one-group
shape also has `C = 0` and `C_state = 0`; the g192 shape has `C = 192`
(intra-slice cut edges) and `C_state = 32` (each bank's first level reads its
reg node in the bank's last group).  The only cross-slice activity is the
per-cycle barrier and the register commit.

## 3. Correctness

`schema.validate` accepts the EIR.  The driver finds `clock`/`reset` through
`gsim_port_*`, sets `reset=0` and `clock=1`, and runs 100,000 steps.  It
accumulates:

- `checksum`: XOR of all 32 outputs every 64 cycles.
- `stream`: FNV-1a over all 32 outputs on **every** cycle (untimed pass).
- `final`: XOR of the outputs after the last step.

T=1/2/4/8 produce identical values:

| design | checksum | stream | final |
|---|---|---|---|
| 1024 levels, one group/bank | `000000000f9e4800` | `869527b47deb2583` | `00000000d81edf40` |
| 1024 levels, g192 | `000000000f9e4800` | `869527b47deb2583` | `00000000d81edf40` |
| 1536 levels, one group/bank | `0000000094bd1000` | `1b7998df373eeb83` | `00000000dce9c190` |

A mismatch aborts `run.py` before timing or writing a table.  The timed runs
also re-check the every-64 `checksum` and `final` against the verified values.

## 4. Method

- Host: 24-core Intel Core Ultra 9 275HX, one thread per core, 18-19 GB
  available.  A fixed-iteration integer microbenchmark measured the same speed
  on every core, so the T=8 core set `3,4,5,8,9,10,11,12` is homogeneous.
- Compiler: `clang++ -O3 -std=c++17 -pthread -latomic`.
- Codegen: `--activation maskor --dirty-regs --lazy-pre --commit-changed
  --mt-absorb poll`, plus `--threads N` and the contiguous owner map.
- Builds: `build.lock`, cores `3,4,5`.
- Timing: `bench.lock`, one process at a time, cores `3` / `3,4` /
  `3,4,5,8` / `3,4,5,8,9,10,11,12` for T=1/2/4/8.
- Rounds: 3 interleaved rounds per point, median wall, 100,000 cycles.
- `GSIM_MT_PIN` pins worker `q` to the `q`-th allocated core.  Without it T=8
  was bimodal (0.117 s and 0.164 s for 50k cycles) as workers migrated; with it
  the three T=8 rounds agree to within about 1%.
- T=1 is the single-thread codegen path; T>1 is the MT code path.  This is the
  same baseline convention used by the M1-M3 reports.

## 5. Results: 32 x 1024, one group per bank (40,960 ops/cycle)

| T | cores | median wall (s) | speedup | efficiency | ns/cycle | residual overhead | user/wall | .text (KB) |
|---|---|---|---|---|---|---|---|---|
| 1 | 3 | 0.7636 | 1.00x | 1.000 | 7636 | - | 1.00 | 259.4 |
| 2 | 3,4 | 0.4420 | 1.73x | 0.864 | 4420 | 0.60 us | 1.99 | 246.1 |
| 4 | 3,4,5,8 | 0.2675 | **2.85x** | 0.714 | 2675 | 0.77 us | 3.96 | 247.9 |
| 8 | 3,4,5,8,9,10,11,12 | 0.2485 | 3.07x | 0.384 | 2485 | 1.53 us | 7.89 | 248.3 |

`residual overhead` is measured wall per cycle minus `T=1 wall per cycle / T`.
`user/wall` is the sum of process CPU time divided by wall.

Round-to-round spread was below 2% for every point:
T=1 0.7596-0.7676 s, T=2 0.4357-0.4435 s, T=4 0.2675-0.2699 s,
T=8 0.2474-0.2496 s.  Model source is 2.81 MB; `cross fields = 0`,
`slice_static_ops` is 20,480 / 10,240 / 5,120 per slice for T=2/4/8.

## 6. Results: g192 grouping (40,960 ops/cycle)

The same EIR with groups capped at 192 ops on bank boundaries.  This adds 224
groups, 192 intra-slice cut edges, more active words and field writes at group
boundaries, but no cross-slice fields.

| T | median wall (s) | speedup | efficiency | ns/cycle | residual overhead | groups/slice |
|---|---|---|---|---|---|---|
| 1 | 0.7637 | 1.00x | 1.000 | 7637 | - | 224 |
| 2 | 0.4417 | 1.73x | 0.864 | 4417 | 0.60 us | 112 |
| 4 | 0.2703 | **2.83x** | 0.706 | 2703 | 0.79 us | 56 |
| 8 | 0.2426 | 3.15x | 0.394 | 2426 | 1.47 us | 28 |

The result is unchanged within noise.  The one-group-per-bank point is not an
artifact of coarse grouping; the scheduler handles 224 groups with intra-slice
field traffic the same way.

## 7. Results: 32 x 1536, one group per bank (61,440 ops/cycle, auxiliary)

| T | median wall (s) | speedup | efficiency | ns/cycle | residual overhead | user/wall |
|---|---|---|---|---|---|---|
| 1 | 1.1604 | 1.00x | 1.000 | 11604 | - | 1.00 |
| 2 | 0.6385 | 1.82x | 0.909 | 6385 | 0.58 us | 1.99 |
| 4 | 0.3756 | 3.09x | 0.772 | 3756 | 0.86 us | 3.98 |
| 8 | 0.2889 | 4.02x | 0.502 | 2889 | 1.44 us | 7.94 |

Raising the work per bank by 1.5x raises T=8 from 3.07x to 4.02x and T=4 from
2.85x to 3.09x while the residual overhead stays near 1.4-1.5 us.  That is the
signature of a fixed per-cycle cost, not a scaling defect in the partition.

## 8. Bottleneck

Three independent measurements agree on the per-cycle synchronization floor:

1. The residual overhead is roughly flat in the work per cycle: 0.58-0.60 us at
   T=2, 0.77-0.86 us at T=4, 1.44-1.53 us at T=8 across 40,960 and 61,440
   ops/cycle and both groupings.
2. `bench/mt/barrier_bench` (sense-reversing spin with `sched_yield`, the same
   shape as the codegen barrier) on the same core sets measured 0.46 us at T=2,
   0.69 us at T=4 and 0.81 us at T=8 with 250 ops of work per thread, and
   0.38 us at T=8 with no work.  The codegen adds the OR reduction, the commit
   handshake and the settle wrapper on top of that.
3. `user/wall` is about T: the workers are resident on their cores and spend a
   large fraction of each cycle spinning at the commit wait and the barrier.
   `slice_static_ops` is exactly equal across slices, so no slice is doing more
   work than another, and `cross_fields = 0` removes cross-slice field traffic.

At T=8 with 1024 levels the ideal per-slice work is 0.95 us/cycle, below the
~1.5 us fixed cost, so adding threads cannot help.  At T=4 the ideal work is
1.91 us against 0.77 us of overhead, which is why T=4 reaches 2.85x rather than
4x.  This is the expected behavior of a per-cycle barrier execution model, and
it is what the 1536-level point confirms.

## 9. Conclusion

The MT execution model works: with 32 independent banks and zero cross-slice
fields it scales to 2.85x at T=4 (target 2.5x) and 3.07x at T=8, to 2.83x /
3.15x with g192 grouping, and to 3.09x / 4.02x when each bank carries 1.5x more
work.  Correctness is exact: every output on every one of 100,000 cycles is
identical across T, in both grouping shapes.

The earlier NPC negative result therefore belongs to that workload's activation
and dependency graph, not to the MT mechanism.  For designs with bank-level
parallelism the prototype's wavefront scheduler delivers real speedup; the
remaining limit is the per-cycle barrier plus commit handshake, which dominates
once a slice has less than about 1-2 us of work.

## 10. Reproduce

```sh
python3 bench/mt/synth/run.py
python3 bench/mt/synth/run.py --group-ops 192 \
    --out-dir out/mt/synth_g192 \
    --results-dir bench/results/mt/synth/g192
python3 bench/mt/synth/run.py --levels 1536 \
    --out-dir out/mt/synth1536 \
    --results-dir bench/results/mt/synth/levels1536
```

Raw numbers and the generated markdown tables are in
`bench/results/mt/synth/synth.json`, `bench/results/mt/synth/synth.md`, and the
`g192/` and `levels1536/` subdirectories.  Model sources and binaries stay under
`out/mt/` (gitignored).  `gen_synth.py` regenerates the EIR, groups and owner
maps without building; `run.py --skip-build` reuses existing models.
