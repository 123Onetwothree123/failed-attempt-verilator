# MT report: multi-threaded EIR simulator (negative on NPC, opt-in release)

Date: 2026-12-06. Owner: lead. Integration branch `mt-lead` (worktree
`/home/abc/gsim-sv-proto-mtlead`), based on master `597f6ac` (P7 defaults:
`lazy-pre` + `commit-changed`). **Status: on NPC, MT is a negative result as a
default. The single-thread model remains the product and the default
performance claim. The MT build ships opt-in as `release/build.sh --threads N`
because it is still much faster than Verilator at the same or higher thread
count; see sections 9 and 10.**

The work built a real `std::thread` EIR simulator with bit-identical results
at T=2, measured it fairly against Verilator at the same thread count, and
showed that synchronization and cross-slice field traffic cost more than the
available parallelism on this design.

## 1. Baseline (same host, isolated cores, 3-round medians)

| build | wall s | vs Verilator | cycles | correctness |
|---|---:|---:|---:|---|
| Verilator `--threads 1` | 12.76 | 1.00x | 1,510,403 | golden |
| Verilator `--threads 2` | 9.68 | 1.32x | 1,510,403 | golden |
| Verilator `--threads 4` | 7.01 | 1.82x | 1,510,403 | golden |
| GSIM (single-thread, no MT) | 2.870 | 4.45x | 1,510,403 | golden |
| **T=1 prototype, clang 23 `-O3` + P7** | **3.904** | **3.27x** | 1,510,403 | golden |
| T=1 prototype, GCC 16 `-O3` + P7 | 4.1788 | 3.05x | 1,510,403 | golden |
| T=1 prototype, GCC PGO + P7 (workload-specific) | 2.9758 | 4.29x | 1,510,403 | golden |

The product point is the clang plain build: 3.904 s, 3.27x Verilator
single-thread, and 1.36x the GSIM wall (0.735x GSIM speed). T=1 source
`model.cpp` sha
`da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398`.

## 2. What was measured before writing parallel code

- **Settle is exactly one pass.** 1,514,230 settle calls, 0 leftover activity
  words, 0 backward activations. The pre-edge settle executes 3.3e-5 of the
  ops and is elided when no input setter ran (`--lazy-pre`).
- **g192 DAG**: 795 groups / 100 activity words, 91 topological levels (max
  width 26), 4,356 cross-group value edges, max fanout 161, max fanin 36,
  A=21,494 ops/cycle, G=136.2 active groups/cycle, one real component plus a
  singleton.
- **Level-synchronous MT is dead**: 90+ levels need >200 barriers/cycle. A
  static contiguous split leaves at least one slice idle on 77.5% of cycles;
  block-cyclic owner maps fix per-cycle balance.
- **Barrier**: 98 ns at T=2, 165 ns at T=3, 222 ns at T=4 in isolation
  (spin + yield, padded). The runtime barrier measured 477 ns/call in the
  model (3.17 calls/cycle) -- 5x the microbenchmark.
- **Cross-slice cost is the dominant term**: 2,810 cross-slice fields for a
  balanced T=2 split; 26 for the nearly-serial skew. The measured per-field
  cost is ~3.0 ms per cross field over the full image (2 ns/field/cycle),
  and the atomic version costs ~37 cross-core RMWs/cycle.
- **Verilator MT**: corrected baseline (an early build silently used
  `--threads 3` because `taskset` clamped `NPROC_MAX`): T=2 9.68 s, T=4
  7.01 s, T=8 6.97 s. All golden.

## 3. Implementation

- `gen/eir/codegen.py --threads N`: owner-map slices, per-slice private
  activity words, per-(producer,target) cross-slice inbox/bitmap, P7
  producer-candidate commit (per-slice `dr/nd/dp`), `--lazy-pre`, maskor.
- T=1 is byte-identical to the frozen P7 model; no `<thread>`/`<atomic>` in
  the T=1 source.
- T=2/T=4 use `std::thread`, a padded spin barrier, per-thread pinning
  (`GSIM_MT_PIN`), atomic relaxed fields for cross-slice values, and a
  load-first drain (only non-zero inbox words are exchanged) plus a
  795-bit double-buffered plain pending bitmap.
- Owner maps: `bench/mt/owner_map_t2_skew.json`, `owner_map_t2_tail50.json`,
  `owner_map_t2_cont.json`; K=64/T=4 in `bench/mt/partitions.json`.
  Build: `bench/mt/build_mt.py`.

## 4. Final measurements

T=2 is the only MT point that was completed; T=4/T=8 were stopped by the
rule (T=2 already below 1.15x; T=4 is statically above G2).

| build | compiler | T | wall s | vs T=1 | vs Verilator same T | RSS KiB | .text B | golden |
|---|---|---:|---:|---:|---:|---:|---:|---|
| frozen T=1 | clang 23 `-O3` | 1 | **3.904** | 1.000x | 3.27x (V1 12.76) | 136,056 | 1,017,687 | PASS |
| frozen T=1 | GCC PGO | 1 | 2.9758 | 1.311x | 4.29x | 136,520 | 1,451,865 | PASS (workload-specific) |
| **T=2 best skew (794+1)** | clang 23 `-O3` | 2 | **5.002** | **0.780x** | 1.94x (V2 9.68) | 136,152 | 1,049,879 | PASS |
| T=2 K=64 atomic poll | clang 23 `-O3` | 2 | 10.871 | 0.359x | 0.89x | 136,332 | 1,320,775 | PASS |
| T=2 K=64 bitmap defer | clang 23 `-O3` | 2 | 11.640 | 0.335x | 0.83x | 136,3xx | 1,310,455 | PASS |
| T=4 / T=8 / PGO+MT | -- | -- | **not built** | -- | -- | -- | -- | -- |

T=2 golden: UART 513 B sha
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, code 0, 1,510,403 cycles;
200k prefix 80 B sha
`1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
M3's 3-round A/B: T=1 3.903/3.904/3.907; T=2 skew 4.976/5.002/5.021
(variance 0.10% / 0.90%). The merged-tree recheck is recorded in section 8.

### 4.1 Cost decomposition (T=2 K=64 atomic, 10.871 s)

| component | seconds | share |
|---|---:|---:|
| barrier (477 ns x 3.17/cycle) | 2.290 | 21.1% |
| active work (slowest slice, model) | 2.018 | 18.6% |
| serial (pre/commit) | 0.058 | 0.5% |
| cross-slice field cache-line traffic + extra pass cost | **6.506** | **59.8%** |

The RMW is not the main cost: plain fields (no field atomics) run 9.825 s,
only 9.6% faster than 10.871 s. The bitmap removes the per-word RMW but is
11.640 s (0.335x); pending stores/loads add ~0.77 s and the field cache-line
traffic remains. `is_lock_free()` is true only for `atomic<uint64_t>`; the
class-1/wide atomics use libatomic but disabling them was neutral, so they
are not the bottleneck.

The skew decomposition is work 3.645 + barrier 0.740 + serial 0.058 + cross
0.581 = 5.024 s. The nearly-serial split still loses because the barrier alone
exceeds the ~0.2 s work saving.

## 5. Why T=4 / G2 is unreachable

Static partition analysis over 18,429 contiguous T=4 splits:

- 3,332 splits have static balance <1.5; only 6 of those have <500 cross
  fields.
- With balance <1.5 the minimum cross count is **1,421** fields.
- With cross <500 the minimum balance is **3.56**.
- No split has both cross <500 and balance <1.5.

The T=4 base (work + barrier, no cross traffic) is **2.305 s**, already above
the G2 threshold 2.167 s (T=1 3.9015 / 1.8). G2 is therefore arithmetically
unreachable on this design even with free communication.

## 6. Conclusion

**Synchronization and cross-core communication cost more than the parallel
gain. The EIR's activity granularity is too fine for this execution model.**
A balanced split creates ~2,800 cross-slice fields; the resulting cache-line
traffic and barrier cost make MT slower than the single-thread model (best
0.780x). A nearly-serial skew split avoids communication but has no parallel
work (0.780x). Removing the inbox RMW (bitmap), the field atomics (plain), or
improving affinity does not change the verdict.

The default product remains the single-thread clang + P7 model at 3.904 s
(3.27x against the 12.76 s Verilator build in this A/B; 1.36x the GSIM wall).
GCC PGO remains a separate workload-specific release candidate at 2.976 s.

**Release framing:** the negative result is against the model's own T=1, not
against Verilator. T=2 is still 1.94x Verilator T=2 and 1.40x Verilator T=4
(section 9), so the MT build is shipped opt-in (`--threads N`) and is not
part of the default performance claim. The MT design is also effective when
the workload exposes coarse parallel structure (section 10).

If MT is revisited for NPC, the only plausible direction is a different
execution model: coarse Verilator-style mtasks with few cross edges,
replication of hot shared groups to avoid field transfer, or a per-op
persistent-field model. All require re-grouping and a new code generator, not
an incremental change to this EIR backend.

## 7. Branches and reproducibility

| branch | worktree | HEAD | purpose |
|---|---|---|---|
| `master` | `/home/abc/gsim-sv-proto` | this report commit | integration; fast-forwarded from `mt-lead` and pushed |
| `mt-lead` | `/home/abc/gsim-sv-proto-mtlead` | this report commit | integration, gate, this report |
| `m1-design` | `/home/abc/gsim-sv-proto-m1` | `c7b1c08` | measurements, partition, `MT-DESIGN.md` |
| `m2-mt` | `/home/abc/gsim-sv-proto-m2` | `3664a94` | MT codegen, owner maps, diagnostics |
| `m3-bench` | `/home/abc/gsim-sv-proto-m3` | `c6396c9` | correctness, fair A/B |
| `m4-synth` | `/home/abc/gsim-sv-proto-m4` | `d4cd8d4` | synthetic parallel benchmark, merged |
| `m5-release` | `/home/abc/gsim-sv-proto-m5` | `16632aa` | opt-in MT release integration, merged |

The integration master contains the P5/P6/P7 work (clang, PGO, lazy-pre,
commit-changed defaults) plus the MT codegen behind `--threads N`. The T=1
default source is unchanged: generating with no MT flags from the merged
master produces `model.cpp` `da14bec0...` and no `<thread>`/`<atomic>`.

Key artifacts:

- `MT-DESIGN.md` (M1): g192 measurement, K scan, Pareto, cost model.
- `SYNTH-MT.md` (M4): 32-bank synthetic benchmark, scaling, correctness.
- `bench/mt/`: `trace_active.py`, `dag.py`, `sim_partition.py`,
  `partition_fields.py`, `barrier_bench.cpp`, `verilator_mt.sh`,
  `build_mt.py`, `ab_mt.py`, `check_mt.py`, owner maps.
- `bench/mt/synth/`: `gen_synth.py`, `synth_main.cpp`, `run.py`;
  results in `bench/results/mt/synth/`.
- `bench/results/mt/`: raw traces (gitignored), partition sim, Verilator
  baseline, `final/report.md`, `final/ab-t2-skew/`.
- T=1 build:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --out MODEL \
  --dirty-regs --activation=maskor --lazy-pre --commit-changed --threads 1
clang++ -O3 -std=c++17 -I MODEL MODEL/model.cpp bench/npc_main.cpp \
  -o npc_t1 -latomic -pthread
```

- T=2 best skew:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --out MODEL \
  --dirty-regs --activation=maskor --lazy-pre --commit-changed \
  --threads 2 --mt-absorb poll \
  --partition bench/mt/owner_map_t2_skew.json
clang++ -O3 -std=c++17 -pthread -latomic -I MODEL MODEL/model.cpp \
  bench/npc_main.cpp -o npc_t2
```

All timings use `flock /home/abc/gsim-probe/bench.lock` and `taskset`;
builds use `flock /home/abc/gsim-probe/build.lock`. Golden checks cover the
200k prefix and the full image.

## 8. Merged-tree recheck

The final gate was rebuilt from the merged `mt-lead` codegen:

- T=1 `model.cpp` sha `da14bec0...`. Clean runs: **3.882 / 3.888 s**
  (user 3.835/3.836; one round waited on `build.lock`). Golden full image.
  M3's independent 3-round median is 3.904 s.
- T=2 skew model regenerated from the merged codegen (the M2 pre-bitmap model
  is not identical; the merged codegen adds the bitmap buffer path even in
  poll mode). Clean full runs: **4.952 s** and **4.968 s** (user 9.785/9.812;
  two earlier rounds waited on `build.lock`). Golden full image and 200k
  prefix (80 B `1d40202d...`). M3's independent 3-round median is 5.002 s.
- Merged-tree speedup 3.885/4.968 = **0.782x**; the verdict is unchanged.
- M3's frozen A/B raw data: `bench/results/mt/final/ab-t2-skew/`.

## 9. Same-thread comparison and release framing

The negative result in sections 4-6 is against the model's own T=1. The fair
cross-simulator comparison on the primary image is:

| T | GSIM wall s | Verilator same T s | ratio (Verilator / GSIM) |
|---|---:|---:|---:|
| 1 | 3.904 | 12.76 | 3.27x |
| 2 | 5.002 | 9.68 | 1.94x |
| 2 vs Verilator T=4 | 5.002 | 7.01 | 1.40x |

- T=2 is **0.780x** of its own T=1: on this design the barrier and cross-slice
  field traffic cost more than the available parallelism.
- It is still **1.94x** Verilator at the same thread count and **1.40x**
  Verilator at T=4. MT therefore changes the reference comparison but does
  not beat the single-thread release.
- NPC T=4 and T=8 were not covered (stop rule fired after T=2); T=4 also has
  no owner map that passed the design screen. They are not reported as
  passes or as speedups.
- Release framing: the default remains T=1 (3.904 s). MT is opt-in through
  `release/build.sh --threads N` (`$OUT/model_tN`, `$OUT/npc_tN`,
  `-pthread -latomic`), and is not part of the default performance claim.
  `release/run.sh --pin LIST` sets `GSIM_MT_PIN`; the caller supplies the
  core set with `taskset`.

## 10. Synthetic parallel benchmark

NPC's negative result is about NPC's dependency graph, not about whether the
MT execution model can exploit parallelism. `SYNTH-MT.md` removes the NPC and
tests a design built for the model: **32 independent clocked banks**, each a
1024-level comb chain with one 32-bit state register, no cross-bank value
dependency, and contiguous owner maps that give each slice whole banks. The
EIR is generated by `bench/mt/synth/gen_synth.py`; `cross_fields = 0` for
every T.

Correctness: 100,000 cycles, all 32 outputs checked every cycle (FNV-1a) and
every 64 cycles (XOR). T=1/2/4/8 produce identical checksums
(`000000000f9e4800`, stream `869527b47deb2583`, final `00000000d81edf40`),
for both the one-group-per-bank and g192 groupings.

| T | cores | wall s | speedup | efficiency | ns/cycle |
|---|---|---:|---:|---:|---:|
| 1 | 3 | 0.7636 | 1.00x | 1.000 | 7636 |
| 2 | 3,4 | 0.4420 | 1.73x | 0.864 | 4420 |
| 4 | 3,4,5,8 | **0.2675** | **2.85x** | 0.714 | 2675 |
| 8 | 3,4,5,8,9,10,11,12 | 0.2485 | 3.07x | 0.384 | 2485 |

- g192 grouping: T=4 2.83x, T=8 3.15x.
- 1536 levels (61,440 ops/cycle): T=4 3.09x, T=8 4.02x.
- All slices have equal static ops; the residual is the per-cycle barrier and
  commit handshake (0.60/0.77/1.53 us/cycle at T=2/4/8), matching the isolated
  barrier bench. T=8 at 1024 levels has only 0.95 us of work per slice, so it
  is synchronization-bound; the 1536-level variant raises T=8 to 4.02x.
- Pinning matters: without `GSIM_MT_PIN`, T=8 was bimodal from worker
  migration; the runner pins worker q to the q-th allocated core.

**Conclusion:** the MT execution model is effective when the design exposes
coarse, independent parallelism (T=4 2.85x, target 2.5x met). NPC is the
design-dependent negative case because its fine-grained dynamic activity
creates 2,800 cross-slice fields for any balanced split. MT is released as an
opt-in (`release/build.sh --threads N`), not as the default performance claim.
