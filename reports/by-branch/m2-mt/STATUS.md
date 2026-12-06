# M2 status: parallel EIR codegen (P7 base)

Branch `m2-mt`, worktree `/home/abc/gsim-sv-proto-m2`. Merged `origin/master`
`defbe40` (P6 cross-validation on P7) and `m1-design` (g192 K=64 owner maps).
This status covers the T=1 identity check and the T=2 milestone/stop verdict.

## T=1 baseline (P7, g192, maskor)

Command:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --dirty-regs \
  --activation=maskor --lazy-pre --commit-changed --out /tmp/p7_t1
```

Generated source (clang and gcc use the same source):

```
model.cpp sha256 da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398
model.h   sha256 79ff965a17f597b8321f74f842e7b2bca9e81e7dedc9b9a8d20d7538080ef401
```

`--threads 1` emits no `<thread>`/`<atomic>`, no MT destructor, and the original
`settle_cN()`/`settle()`/`commit()`/`step()` shape. The P7 lazy-pre path is
shared by T=1 and T>1; T>1 uses `inputs_dirty_` in its own step, not a second
pre semantic.

Reference T=1 clang plain is 3.9015 s (P6 cross-validation, same model). GCC
plain 4.1788 s and GCC PGO 2.9758 s are recorded by P6; PGO was not used here
because the T=2 stop rule fired before T=4.

## Implemented on P7

- `gen/eir/codegen.py`: `--threads N` (default 1), `--partition auto|FILE`,
  `--mt-absorb defer|poll`; default N=1 output remains the P7 model.
- Generic owner map: `owner[g]`, per-slice group/owned-word lists,
  `myact_[T][128]` (plain, 128 B padded), `out_[T][T][16]` per-producer cross
  masks, `inbox_[T][T][16]` `std::atomic<uint64_t>` (relaxed pre-check, release
  `fetch_or`, acquire `exchange`).
- Cross-slice fields are `std::atomic<T>` with relaxed load/store; same-slice
  fields stay plain. maskor is preserved: value store is branchless, same-slice
  activation is `f |= mask & (0-_t)` / `myact_[w] |= mask & (0-_t)`. Cross-slice
  targets are accumulated under `if (_t)` into `out_[q][owner][word]` and
  flushed once per chunk (poll) or pass (defer), batching all fields of a group
  that hit the same target word into one `fetch_or`.
- P7 commit semantics with the MT correctness fix: each slice keeps
  `dr[c][q]/nd[c][q]/dp[c][q]`; the producer does
  `if (_n != reg && !dp[idx]) { dp[idx]=1; dr[nd++]=idx; }`, and commit clears
  `dp` while walking candidates. This is required because fixed-point passes
  re-evaluate the same reg; without `dp` the list could overflow `n_regs[c]`.
  Candidate lists remain `n_regs[c]` sized. Commit is serial; ~24 candidates per
  step after P7, so parallel commit was not worth implementing.
- Threads: T-1 workers plus main slice 0; padded sense-reversing barrier with
  per-thread OR slots, `pause` and `sched_yield(1024)`; step/commit generations;
  optional `GSIM_MT_PIN`. Pre settle is elided through `inputs_dirty_`.
- `bench/mt/build_mt.py`: builds T=1/2/4/8 for clang and gcc under
  `build.lock`, with `-latomic`, P7 flags, sha/`.text`/compile-time JSON.
  T=1 sha is checked against `da14bec0...`.

## T=2 correctness and timing

| build | prefix 200k | full 1,510,403 | wall median (runs) | user/wall |
|---|---|---|---|---|
| T=1 clang (reference) | golden | golden | 3.9015 s (P6) | 1.00 |
| T=2 defer clang | golden | golden | 11.594 s (1) | 1.98 |
| T=2 poll clang | golden | golden | **10.871 s** (10.858/10.871/10.944) | 1.98 |

Speedup against T=1 clang: defer 0.337x, poll **0.359x**. All runs: 1,510,403
cycles, good trap, UART sha
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`.
Prefix sha `1d40202d...` for both. RSS 136 MB.

T=2 model source: poll `ac101641...`, defer `6a1677d9...`. `.text` (clang)
poll 1,380,432 B, defer 1,360,784 B. Prefix: T=1 0.55 s class, T=2 poll
1.47 s, defer 1.56 s.

### Counters (poll, 200k prefix, instrumented copy)

203,827 `step()` calls:

| counter | total | per cycle |
|---|---:|---:|
| barrier passes (both threads) | 415,272 | 2.04 |
| inbox `exchange` nonzero | 2,999,842 | 14.7 |
| `fetch_or` after batching | 4,484,688 | 22.0 |
| group evaluations | 29,056,077 | 142.6 |
| nonzero activity words touched | 10,693,590 | 52.5 |

T=1 group evaluations are 25,092,991 (123.1/cycle); T=2 evaluates only 1.16x
more groups. The pass count is ~1 post pass per phase; the loss is shared-state
traffic, not pass explosion.

### Cross-field / partition diagnostics (pre-P7 map, same structure)

| partition | cross fields | cross pairs | 200k wall |
|---|---:|---:|---:|
| T=1 | 0 | 0 | 0.716 |
| 2 slices, one group in slice 1 | 26 | 51 | 0.777 |
| 2 contiguous halves | 2,172 | 16,379 | 1.301 |
| M1 K=64 block-cyclic | 2,810 | 17,851 | 1.523 |

Fixed MT overhead is ~8% on the skew map; a real split adds 0.5-0.75 s on the
prefix from cross fields/activations. `perf` is not installed, so hardware
cache-miss counters are unavailable; this partition A/B is the evidence for M1
risk #1. Disabling non-class-0 atomics changed nothing (1.523 s), so the
1017-bit/class-1 atomics are not the measured bottleneck; they remain a
correctness assumption for any future work.

## Diagnostics requested after the first T=2 result

All prefix diagnostics use the P7 T=2 poll model unless stated; full runs are
clang on cores `3,4` under `bench.lock`.

| # | diagnostic | result |
|---|---|---|
| 1 | barrier time | 1,290,292 calls, 617.5 ms total, 477 ns/call; 3.17 barriers/cycle. Barrier is ~40% of the 1.52 s prefix wall. |
| 2 | affinity | no pin: main cpu 4, worker cpu 3; `GSIM_MT_PIN=3,4`: main 3, worker 4; no migration. Pin changes prefix 1.524 -> 1.507 s (1.1%). |
| 3 | `is_lock_free` | `atomic<uint64_t>` 1; `atomic<gs_u128>` 0; `atomic<W3/W4/W16>` 0. Class-1 and all wide atomics use libatomic, not lock-free. |
| 4 | plain-field full | 9.825 s vs 10.871 s atomic (9.6% faster). Atomics are not the main cost. |
| 5 | T=2 Pareto full | see below; best is the nearly-unsplit skew map |

T=2 Pareto (full, clang, golden for every point):

| owner map | cross fields | cross pairs | full wall | vs T=1 |
|---|---:|---:|---:|---:|
| skew: one group in slice 1 | 26 | 51 | 5.024 s | 0.777x |
| tail 50: last 50 groups in slice 1 | 447 | 3,254 | 6.518 s | 0.599x |
| contiguous halves | 2,172 | 16,379 | 9.044 s | 0.431x |
| M1 K=64 | 2,810 | 17,851 | 10.871 s | 0.359x |

The best real T=2 point is 0.777x (still slower than T=1); no partition reaches
1.05x, let alone 1.15x.

### 795-bit double-buffered bitmap (defer)

Added `--mt-absorb bitmap`: `pending_[2][T][T][16]` plain, 128 B rows;
producer accumulates `out_[q][target][word]` and plain-stores it at pass end;
consumer reads the previous buffer after the pass barrier and merges it into
`myact_`. No per-word atomics. Source: `/tmp/bm_t2`. Golden full, all three
runs `0a299b...`.

| build | full wall (runs) | speedup | pass / pending store / pending load |
|---|---:|---:|---:|
| T=2 poll atomic | 10.871 s | 0.359x | 2.04 passes/cycle, 14.7 exchange, 22.0 fetch_or/cycle |
| T=2 bitmap defer | **11.640 s** (11.681/11.617/11.641) | **0.335x** | 2.04 passes/cycle, 13.0 pending stores, 13.0 loads/cycle |

Bitmap removes the atomic RMWs but does not recover the wall; the remaining
cost is the barrier (~477 ns/call, 40%) plus cross-slice field cache traffic
(plain-field only saves 9.6%). T=4 was therefore not attempted; T=8 and PGO
were not reached.



## Stop verdict (final)

Best T=2 is the nearly-unsplit skew map (794 groups in slice 0, one in slice 1,
26 cross fields): **5.024 s median** (5.024 / 5.041 / 4.996), **0.777x** against
T=1 clang 3.9015 s. K=64 atomic poll is 10.871 s (0.359x); K=64 bitmap defer is
11.640 s (0.335x). Every T=2 point is slower than T=1, so the T=1 model is the
release.

Decomposition: barrier is 477 ns/call at 3.17 calls/cycle, about 1.5 s over the
full image (40% of the prefix wall); cross-slice field cache-line traffic adds
the rest. Removing the inbox RMWs with the 795-bit bitmap makes the wall worse
(11.64 s), and making every cross field plain saves only 9.6% (9.825 s vs
10.871 s). The model is communication/synchronization-bound; the available
parallel granularity in this EIR group partition is too coarse to amortize the
cross-core cost. T=4 and T=8 were not built (stop rule); G1 is covered only for
T=1 and T=2.

If this line is ever resumed, the only plausible direction is a different
execution model: Verilator-style coarser mtasks, replicating hot groups per
thread, or a redesigned grouping/code generator. It is not a small change to
the current EIR pass structure and was not attempted.

## Final artifacts

| item | path |
|---|---|
| T=1 model (P7, `da14bec0...`) | `out/mt/model_t1_final/` |
| T=1 clang/gcc binaries | `out/mt/npc_t1_clang`, `out/mt/npc_t1_gcc` |
| T=2 skew owner map | `bench/mt/owner_map_t2_skew.json` |
| T=2 skew model / clang binary | `out/mt/model_t2_skew/`, `out/mt/npc_t2_skew_clang` |
| T=2 K=64 poll model / binary | `out/mt/model_t2_k64_poll/`, `out/mt/npc_t2_k64_poll_clang` |
| T=2 K=64 bitmap model / binary | `out/mt/model_t2_k64_bitmap/`, `out/mt/npc_t2_k64_bitmap_clang` |
| T=2 Pareto tail50 / contiguous | `out/mt/model_t2_tail50/`, `out/mt/model_t2_cont/` |
| barrier / plain diagnostics | `out/mt/npc_t2_barrier_stat`, `out/mt/npc_t2_plain_clang` |
| build script | `bench/mt/build_mt.py` |

`out/` is gitignored; the owner maps, generator, build script and STATUS are
tracked. Rebuild any point with `build_mt.py --threads N --partition FILE`
(the script runs under `build.lock`, uses `-latomic`, and checks the T=1 sha).

Final branch `m2-mt`, HEAD is the commit containing this STATUS.

## Reproduction

```sh
# T=1 source identity
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --dirty-regs \
  --activation=maskor --lazy-pre --commit-changed --out /tmp/p7_t1
sha256sum /tmp/p7_t1/model.cpp   # da14bec0...

# T=2 best point: skew owner map
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --dirty-regs \
  --activation=maskor --lazy-pre --commit-changed --threads 2 \
  --mt-absorb poll --partition bench/mt/owner_map_t2_skew.json \
  --out out/mt/model_t2_skew
clang++ -O3 -std=c++17 -pthread -latomic -I out/mt/model_t2_skew \
  out/mt/model_t2_skew/model.cpp bench/npc_main.cpp \
  -o out/mt/npc_t2_skew_clang
flock /home/abc/gsim-probe/bench.lock -c \
  "taskset -c 3,4 /home/abc/.local/bin/time -f '%e %U' \
   out/mt/npc_t2_skew_clang \
   /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
   --uart-out /tmp/t2.uart"
sha256sum /tmp/t2.uart   # 0a299bbf...

# T=2 K=64 poll / bitmap
python3 -m gen.eir.codegen ... --threads 2 --mt-absorb poll \
  --partition auto --out out/mt/model_t2_k64_poll
python3 -m gen.eir.codegen ... --threads 2 --mt-absorb bitmap \
  --partition auto --out out/mt/model_t2_k64_bitmap

# All T and both compilers (T=1 sha is checked)
python3 bench/mt/build_mt.py --threads 1 2 4 8
```

Tracked owner maps: `bench/mt/owner_map_t2_skew.json`,
`owner_map_t2_tail50.json`, `owner_map_t2_cont.json`; K=64 is in
`bench/mt/partitions.json`. Diagnostics binaries and all model dirs are under
`out/mt/` (gitignored, reproducible from the commands above).

## Handoff

- T=4/T=8 code paths exist and compile but are unvalidated.
- Parallel commit, `cseed_`, PGO, TSan, and wide-field colocatation are not
  implemented because the T=2 stop rule fired.
- The P7 producer-candidate list is safe only with the restored per-slice `dp`
  (implemented here); do not remove it without an epoch/overflow proof.
