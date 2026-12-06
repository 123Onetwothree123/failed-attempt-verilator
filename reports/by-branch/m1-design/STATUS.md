# M1 status: final MT negative result

Branch: `m1-design`. Worktree: `/home/abc/gsim-sv-proto-m1`. Merged
`origin/master` `ed41747` (P7 lazy-pre + commit-changed) on top of `fd66455`.
Current design: `MT-DESIGN.md` section 0; sections 1-13 are the historical
g320 study. The branch is **frozen** after the final commit; M1 makes no
further code, codegen, microbenchmark, K-scan or timing changes.

## Conclusion

**MT is a negative result. Keep T=1.** The best T=2 run is the nearly-unsplit
skew map at **5.024 s (0.777x)**; the bitmap defer build is **11.640 s
(0.335x)**; the best plain-field case is **9.825 s (0.397x)**. No T=2 point
reaches 1.15x. T=4 is statically above G2 (work+barrier 2.305 s > 2.167 s) and
was not built. Synchronization and cross-slice field cache-line traffic cost
more than the parallel gain; the EIR's available parallelism granularity is
too fine for this execution model.

## Final measured table

| T / build | wall | vs T=1 | kind | source |
|---|---:|---:|---|---|
| T=1 clang+P7 | **3.902 s** | 1.000x | measured, 3 runs | `out/mt/g192_p7_clang_t1.{1,2,3}` |
| T=2 skew (26 fields) | **5.024 s** | **0.777x** | measured, full, golden | M2 `STATUS.md` (commit `225e1f9`) |
| T=2 tail50 (447 fields) | 6.518 s | 0.599x | measured, full, golden | same |
| T=2 contiguous halves (2,172) | 9.044 s | 0.431x | measured, full, golden | same |
| T=2 K=64 atomic (2,810) | 10.871 s | 0.359x | measured, full, golden | same |
| T=2 K=64 bitmap defer | **11.640 s** | **0.335x** | measured, 3 runs, golden | same |
| T=2 K=64 plain-field | **9.825 s** | **0.397x** | measured, full, golden | same |
| T=4 | not built | -- | static proof only | section 0.6.5 |

T=2 golden: UART sha `0a299bbf...`, checksum `201d82f4a3363350`, halt PC
`0x80003aa6`, 1,510,403 cycles. The bitmap runs are 11.681/11.617/11.641 s.

## Cost decomposition (T=2 K=64 atomic, 10.871 s)

| component | seconds | share |
|---|---:|---:|
| barrier (477 ns x 3.17/cycle) | 2.290 | 21.1% |
| active work (slowest slice, model) | 2.018 | 18.6% |
| serial (pre/commit) | 0.058 | 0.5% |
| cross-slice field cache-line traffic + extra pass cost | **6.506** | **59.8%** |

Barrier detail: M2 measured 1,290,292 calls, 617.5 ms total, **477 ns/call**,
3.17 barriers/cycle; that is 40% of the 1.52 s prefix and 21% of the full run.
The barrier is much higher than M1's isolated 222 ns microbenchmark; the
runtime number is authoritative.

The RMW is not the main cost: plain-field (no field atomics) is 9.825 s, only
**9.6%** faster than 10.871 s. The bitmap removes the per-word inbox RMW but
is 11.640 s (0.335x), slightly worse than atomic; the pending stores/loads add
~0.77 s and the field cache-line traffic remains. `is_lock_free` is true only
for `atomic<uint64_t>`; `atomic<gs_u128>` and `atomic<W3/W4/W16>` use libatomic,
but disabling non-class-0 atomics was neutral on K=64, so the wide/class-1
atomics are not the measured bottleneck.

The skew decomposition: work 3.645 s, barrier 0.740 s, serial 0.058 s, cross
traffic 0.581 s = 5.024 s. The 26 hot/wide fields cost ~22 ms/field, not the
3.029 ms/field average; the nearly-serial split still loses because the barrier
alone (0.74 s) exceeds the ~0.2 s work saving.

## K scan and owner map

The clang+P7 rescan keeps **K=64**: base **2.305 s** pre-elided (1.99x),
2.429 post passes, barrier 0.817 s, work 1.434 s, serial 0.058 s. K=32 2.44 s,
K=16 2.67 s, K=96 2.74 s. The widefix owner moves groups 55/668/144 -> 2 and
726 -> 1; both wide fields (1017-bit field 299, 138-bit field 1461) become
intra-slice, at +0.14 s (2.443 s). Final file:
`bench/results/mt/owner_map_t4_k64_widefix.json` (795 entries, top-level
`owner`); `bench/mt/partitions.json` T=4 points to it. The base K=64 is
0.13-0.14 s faster but keeps two wide atomics. These are model results, not
MT measurements; they establish the work+barrier floor.

## Static G2/T=4 proof

T=4 K=64 floor = work 1.434 s + barrier 0.817 s + serial 0.058 s = **2.305 s**,
before any cross-slice traffic. G2 (1.8x) is **2.167 s**. The floor alone is
0.138 s above the gate, so **T=4 cannot meet G2 even with zero cross traffic**.
The structural scan also finds no partition with cross fields < 500 and static
balance < 1.5: of 18,429 contiguous triples, 3,332 have balance < 1.5 but only
6 have cross < 500; the minimum cross at balance < 1.5 is 1,421.

## Bitmap cost sensitivity (superseded by measurement)

The atomic cost is 3.029 ms per cross field (calibrated on the measured K=64
point). For 1.15x the model required <= 0.518 ms/field (5.85x reduction) at
T=2 and <= 0.281 ms/field (10.8x) at T=4. At an optimistic 10x the model
predicted T=2 3.20 s / 1.22x and T=4 3.47 s / 1.13x. The measured bitmap is
0.335x and the best plain-field case is 0.397x, so the required reduction was
not achieved. The per-field threshold is a design bound only; the actual
bottleneck is the barrier plus cross-slice cache-line traffic, which the
bitmap does not remove.

## Delivered artifacts

| item | path | state |
|---|---|---|
| final design/result | `MT-DESIGN.md` section 0 | final |
| T=2/T=4 Pareto, full model | `bench/results/mt/pareto_t2.json`, `pareto_t4_sim.json` | complete |
| bitmap sensitivity | `bench/results/mt/bitmap_sensitivity.json` | complete |
| final T=4 owner map | `bench/results/mt/owner_map_t4_k64_widefix.json` / `.txt` | published |
| partition table | `bench/mt/partitions.json` (T=4 widefix) | published |
| K rescan clang+P7 | `bench/results/mt/partition_sim_p7.json` | K=64 unchanged |
| clang cross bench | `bench/results/mt/cross_edge/real_raw_clang.csv` | complete |
| barrier clang | `bench/results/mt/barrier_t4_clang_summary.csv` | 222 ns isolated |
| raw traces / models | `out/mt/*g192*` | gitignored |

## Caveats

- T=4 was not built or measured; the static floor and structural scan are the
  evidence, plus the T=2 measurement. M2 did not attempt T=8 or PGO.
- The 3.029 ms/field model is calibrated on K=64 and underpredicts the 26-field
  skew full run (model 3.93 s / 0.99x, measured 5.024 s / 0.777x). The measured
  full-run Pareto is authoritative; the model is retained only for the
  bitmap-threshold bound.
- The barrier 477 ns is M2's runtime measurement on cores `3,4`; M1's isolated
  222 ns is not representative of the full build.
- The T=2 K=64 and skew maps contain wide/class-1 atomics that are not
  lock-free. They are not the measured bottleneck (plain-field only 9.6%
  faster), but they remain a correctness/portability assumption.
- The ysyx NPC generated config is restored to `CONFIG_SIM_THREADS=1`; the
  original binary is unchanged and golden.

## Commands

Builds under `flock /home/abc/gsim-probe/build.lock`, timing under
`flock /home/abc/gsim-probe/bench.lock`; analysis on core 9. Current T=1:
`clang++ -O3 -std=c++17` on `out/mt/model_g192_p7` with
`--dirty-regs --activation=maskor --lazy-pre --commit-changed`.
