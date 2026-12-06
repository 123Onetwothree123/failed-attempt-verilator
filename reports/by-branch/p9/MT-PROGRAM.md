# MT program: multi-threaded EIR simulator

Date: 2026-12-05. Owner: lead. Base: `master` `47c82eb` (Stage 2 code freeze
`129fcea`). Lead worktree `/home/abc/gsim-sv-proto-mtlead`, branch `mt-lead`.
This is a large-version program: upstream/PR acceptability is out of scope,
bit-identical correctness and a fair same-thread-count comparison against
Verilator MT are the only acceptance criteria.

## 0. Objective

Turn the frozen single-thread EIR model into a real multi-threaded simulator,
then compare it with Verilator at the same thread count on the same image.

Baseline (2026-12-06, master `7970ffd`, Stage 4b maskor default + g192):

| build | wall s | vs Verilator | cycles | correctness |
|---|---:|---:|---:|---|
| Verilator single-thread | 12.761 | 1.00x | 1,510,403 | golden |
| Verilator `--threads 4` | 7.01 | 1.82x | 1,510,403 | golden |
| GSIM (no MT) | 2.870 | 4.45x | 1,510,403 | golden |
| T=1 GCC `-O3` (cross-check) | 5.063 | 2.52x | 1,510,403 | golden |
| **T=1 clang `-O3` (P6, historical)** | **4.583** | **2.79x** | 1,510,403 | golden |
| T=1 GCC `-O3` + P7 (lazy-pre+commit-changed) | 4.1616 | 3.028x | 1,510,403 | golden |
| T=1 GCC `-O3` + P7 (cross-check) | 4.1788 | 3.01x | 1,510,403 | golden |
| **T=1 clang `-O3` + P7 (Gate)** | **3.9015** | **3.27x** | 1,510,403 | golden |
| **T=1 GCC `-O3` + P7 + PGO (release)** | **2.9758** | **4.29x** | 1,510,403 | golden, workload-specific |
| Stage 4b GCC maskor+g192 (historical) | 5.024 | 2.540x | 1,510,403 | golden |

Gate arithmetic on the clang plain baseline (3.9015 s): **G2** (>=1.8x vs
T=1) is T=4 <= **2.168 s**; the 1.98x design target is **1.97 s**; **G3** is
T=4 <= 7.01 s; **GSIM** is 2.870 s, i.e. MT only needs >=1.36x to beat it.
A 1.5x MT result is ~2.60 s: G3 and GSIM pass, G2 does not. Release candidates
are reported as two columns: clang plain (Gate) and GCC PGO + MT (PGO is
workload-specific: trained on the first 200k cycles of the same image).

The MT work targets **maskor + g192** (795 groups, C 24,553, A 21,549.8,
G 266.0/136.5). K is re-scanned on g192 with clang-calibrated costs. Verilator
MT T=4 is 7.01 s (corrected, 4 dedicated cores; T=2 9.68 s, T=8 6.97 s, no
gain over T=4). The first Verilator MT build silently used `--threads 3`
because `taskset -c 3,4,5 make` clamps `NPROC_MAX`; that bug is fixed by
building with `NPROC_MAX=24` and verifying the Verilator command line.

Revised objective (2026-12-06, user decision): **G2 (1.8x) is no longer
targeted** -- the T=4 work+barrier floor (~2.30 s) is already above the
2.17 s G2 threshold even with zero cross-slice traffic. The MT program now
ships the best measured point (T=2 or T=4, whichever is faster):

- **G1** T=2/4/8 bit-identical (200k prefix + full). T=8 is correctness-only.
  Golden: UART 513 B sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0, cycles
  1,510,403, good trap; 200k prefix 80 B sha
  `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- **G2'** best MT point >= **1.15x** vs T=1 -> ship that thread count;
  below 1.15x -> report the negative result and keep T=1.
- **G3** best MT point <= Verilator at the same thread count (7.01 s at T=4,
  9.68 s at T=2).
- Report GCC PGO + MT as a separate release candidate if it is >=5% faster
  than clang + MT (PGO trained on the MT binary; workload-specific).
- Do not keep a slower thread count just to show more threads.

Time box: 4-5 days. Correctness is not negotiable; a mismatch that cannot be
localized to the first cycle/signal is a hard stop for that design.

## 1. Frozen facts that constrain the design

- 795 groups (g192), average ~27 ops (cap 192), group ids are topological;
  group `a` feeds only groups `b >= a`. 100 activity words.
- `active_` is one bit per group in 8-bit words; a settle pass walks groups in
  id order. Within a pass, a field change sets the consumer bit; because the
  order is topological, one pass is normally enough. **Must be measured.**
- Phase split (Stage 3 g320 measurement): pre-edge settle 1.78%, commit 9.36%,
  post-edge settle 88.85%. On g192+maskor the pre-edge share is even smaller
  (3.3e-5 of ops), so it is elided when no input setter ran; commit remains
  serial in the first MT version and is parallelized as a stretch.
- Group bodies are straight-line C++ with stack locals; a group's only
  observable effects are: writes to persistent fields, per-reg next-state
  buffers, per-memory-write buffers, per-display/fwrite buffers, the finish
  flag, and activity bits. **All of these are idempotent**, so a group may be
  evaluated more than once in a phase without changing the committed result.
  This is what makes iterative fixed-point settling legal.
- Dirty-reg commit de-duplicates with `dp%c_[idx]` and appends to a single
  `dr%c_` / `nd%c_` list. `nd%c_` is shared by all reg owners: it must become
  per-slice (or atomic) in MT.
- Input setters and `commit()` run outside settle; they can keep plain
  activity writes if they stay serial.
- Do not build MT on the rejected levers: intra-group sub-cone gating (+80.7%
  slower), algebra (`slice(mux)` +4.07% slower), build flags (<= 1%). MT is
  orthogonal; keep the T=1 code point frozen.

### 1.1 Measured DAG (M1, g192 + maskor)

Independent M1 recomputation on the g192 artifact:

- 91 topological levels (max width 26, max level 4,352 ops).
- 4,356 unique cross-group value edges; max fanout 161 (g198), max fanin 36
  (g656); one real component plus one singleton.
- A = 21,494 ops/cycle, G = 136.2 active groups/cycle.
- 271.3 cross-group activation events/cycle; 5,191 fields, 24,553 field reads.
- Every settle call is one pass, 0 leftover, 0 backward activation.

**Consequence**: a pure level-synchronous scheme (option A) needs ~90 barriers
per settle phase, i.e. ~180 barriers/cycle; A is dead. A static contiguous
split leaves >=1 slice idle on 77.5% of cycles; block-cyclic owner maps are
required for per-cycle balance.

## 2. Candidate designs

### A. Level-synchronous + wave merging

Build the group DAG, compute levels, run same-level groups in parallel, barrier
between levels; merge consecutive levels into waves only when the merged wave
still has no internal dependency (merging consecutive *levels* always has
internal dependencies, so the only safe merge is a wave whose groups are
pairwise independent). Measure the minimum number of barriers/phase for
waves of <= 320 ops/thread. Accept only if barriers/phase is small (<= 8) and
each wave has enough work to amortize a barrier.

### B. Contiguous slices + fixed-point settle (MTask-like)

Partition groups into T contiguous slices `[s_q, e_q)` with balanced static
work (ops, not group count), aligned to 8-group activity words so each 64-bit
word is owned by exactly one slice. Each thread runs its slice in topological
order in a pass:

- intra-slice activation: plain bit set in the owner's private activity word
  (only the owner writes it);
- cross-slice activation: `inbox_[w].fetch_or(bit, release)` on the target
  slice's inbox; the target drains with `exchange(0, acquire)` at pass start;
- fields crossing a slice boundary must be race-free: emit them as
  `std::atomic<T>` with relaxed load/store (or prove an equivalent
  happens-before); count them in M1;
- per pass, each thread counts its cross-slice activations; a barrier returns
  the OR of those counts. If nonzero, run another pass; else the phase is
  settled. First pass is seeded from the activity bits of commit/inputs.
- edges only point forward in group id, hence forward in slice id, so
  convergence is expected in 1-2 passes (worst case T); M1 must measure the
  per-cycle pass count from recorded activation events.

Then `commit()` stays serial (9.36%) for M2; parallel commit is a stretch.

### C. Independent hot components only

Parallelize the weakly connected components of the group DAG, rest serial.
Correctness is trivial, but the DAG has one component, so this is a
fallback only (and should be reported as <= 1.0x on this image).

Selection (2026-12-06, g192 update): **B with a block-cyclic owner map,
K=64 runs (run r -> slice r%4)**. On g192 + maskor, M1 re-scanned K:
K=64 is best (T=4: 2.95 s / 1.70x serial commit with empty-pre elision,
2.53 s / 1.98x with 4-thread commit; K=32 3.09 s, K=16 3.35 s, contiguous
3.94 s). Slice sizes are 199/199/199/198 groups (1.1% static-op spread);
owner SHA `ddfdb34a...` (795 bytes). Cross-slice fields rise to 3,835 and
cross activations to 174.8/phase, so the cache-line cost is the main remaining
risk; M2 must measure it and parallelize commit. T=2/T=8 also use K=64
(T=2 1.63x, T=8 1.51x predicted).

## 3. Workflow and resources

Worktrees/branches:

| phase | worktree | branch | purpose |
|---|---|---|---|
| lead | `/home/abc/gsim-sv-proto-mtlead` | `mt-lead` | program, merge winner, final gate |
| M1 | `/home/abc/gsim-sv-proto-m1` | `m1-design` | measurements + `MT-DESIGN.md` |
| M2 | `/home/abc/gsim-sv-proto-m2` | `m2-mt` | parallel codegen |
| M3 | `/home/abc/gsim-sv-proto-m3` | `m3-bench` | correctness + fair A/B |

Rules for every worker:

- Work only in your own worktree; write `STATUS.md`; commit and
  `git push -u origin <branch>` often.
- No logic comments in code. Docs/comments explain why, not what.
- Builds: `-j2`, always under `flock /home/abc/gsim-probe/build.lock`, one
  benchmark at a time; abort a build/run if `free -g` available < 6 GB.
- Benchmarks: every A/B and any wall-timing run (including prefix/full) must
  be wrapped in `flock /home/abc/gsim-probe/bench.lock -c 'taskset -c ...'`
  (2026-12-05 global rule). Build lock and bench lock must not be taken in
  reverse order; never hold both in one command.
- CPU: M1/M2/M3 build and analysis on cores 3/4/5. S4 lead owns 6/7; never
  touch them. Single-thread A/B runs use `taskset -c 3` exclusively. MT A/B
  uses `taskset -c 3,4,5,8` for T=4 and `3,4,5,8,9,10,11,12` for T=8, only
  when those cores are idle (`ps -eo psr,pcpu,comm` and `pgrep` check). A
  spinning MT run with more threads than dedicated cores is not a valid
  measurement; report "blocked" instead.
- For single-thread runs, accept a measurement only when `wall/user < 1.15`;
  rerun otherwise. For MT, require all assigned cores idle before the run and
  record `user/wall`; rerun if variance > 3%.
- Output: `out/` artifacts under the worker's own worktree. The EIR
  `npc.eir.json` and `npc.groups.g320.json` are already checked out in every
  worktree (tracked files); do not regenerate them unless a task says so.
- Do not edit the ysyx NPC repo unless the task explicitly needs a Verilator
  MT build; if so, never overwrite the existing single-thread build
  directory, use `make CONFIG_SIM_THREADS=N` (makeoverrides are supported) and
  verify the resulting binary path before/after.

## 4. M1: measurements and design (no parallel code)

Worktree `/home/abc/gsim-sv-proto-m1`, branch `m1-design`.

Deliver `MT-DESIGN.md` plus reusable scripts under `bench/mt/`. Required
measurements, all reproducible from the worktree:

1. **Settle iterations.** Instrument a profile build so each settle call
   records how many topological passes it needed and how many groups/ops it
   evaluated per pass. Run the full image (or a long prefix if full is too
   expensive, plus full on the final measurement). Report: fraction of settle
   calls with 1 / 2 / 3+ passes, separately for pre-edge and post-edge; total
   group evaluations vs active-group count. Also report whether the frozen
   single pass is already exact (expected yes) and whether any activation
   targets an earlier group (should be zero).
2. **Group DAG.** Independent recomputation of: levels, groups/level,
   static ops/level, cross-level edges, max fan-in/fan-out, and the minimum
   wave count under a work threshold. Confirm or correct section 1.1.
3. **Per-group fields and edges.** For each group: input fields (read),
   output fields (written), number of consumers crossing the group boundary,
   WAR (write-after-read) hazards on fields across groups, and the list of
   supernodes (static fanout > 100, active fanout). Count fields that would
   cross each candidate partition boundary.
4. **Barrier cost.** Standalone microbench (same `std::thread` + spin
   barrier implementation M2 will use) on cores 3/4/5: ns/barrier for
   T=1/2/4/8, with 0 and 250 ops of dummy work per thread. Include a
   condition-variable variant only as a comparison; the spin barrier is the
   candidate.
5. **Verilator MT baseline.** Same image, `--threads 1/2/4/8`, wall and
   scaling, one run at a time. Build the MT variants without disturbing the
   existing single-thread binary; record the exact command and binary paths.
   If Verilator MT is unusable/broken, say so with the error and keep
   single-thread as the only baseline.
6. **Partition simulation.** Using the recorded per-cycle activity and
   activation events, replay candidate partitions for T=2/4/8: static-ops
   balanced, group-count balanced, activation-balanced, and **block-cyclic /
   stratified** owner maps (the static contiguous split leaves at least one
   slice idle on 77.5% of cycles; the oracle per-cycle split is 1.09). Report
   per-cycle: cross-slice activations, passes needed, per-slice active ops
   balance (max/mean), and predicted wall using the measured per-op cost and
   barrier cost. Pick one owner map for M2 and record its expected T=4 wall.
7. **T=1 invariance.** Confirm which files M2 must not change for the T=1
   path (generated code must be byte-identical for `--threads 1`).

Do not write parallel model code in M1. A standalone barrier microbench and
Python analysis/simulation of the DAG are measurements, not the parallel
implementation.

## 5. M2: parallel codegen

Worktree `/home/abc/gsim-sv-proto-m2`, branch `m2-mt`. Start only after M1's
design lands. Implement option B unless M1's data selects A.

Contract:

- `gen/eir/codegen.py --threads N` (plus the existing arguments); `--threads 1`
  must emit the current generated model unchanged (byte-identical source or
  verified identical object behavior and same code path). T>1 emits slice
  functions and a small thread runtime.
- Runtime: `std::thread` pool created once in the constructor; spin barrier;
  optional `pthread_setaffinity_np` pinning controlled by an option/env;
  destructor joins cleanly. No condition variables in the hot loop.
- Slice partition comes from the generator (static, deterministic) and is
  recorded in `stats.json`.
- Activity: owner-private plain activity words + atomic per-target-slice
  inboxes; release on cross activation, acquire on drain; barrier after each
  pass with an OR-reduction of cross-slice counts; loop until zero.
- Cross-slice fields: atomic relaxed load/store, or a documented
  happens-before proof. Keep the count small via the partition.
- Dirty-reg commit: per-slice dirty lists, merged at commit; each reg is
  appended at most once per slice per cycle.
- Commit and input setters stay serial in M2; parallel commit only if time
  remains.
- Preserve the current `GsimModel` ABI; add a way to select the thread count
  at construction or via `GSIM_THREADS` env for testing. The benchmark builds
  one binary per T if compile-time specialization is materially faster.
- No logic comments.

Order of work: T=2 prefix correct -> T=2 full correct -> T=4 prefix/full ->
T=8 prefix/full -> measure. Keep a T=1 comparison build from the same code
generator to separate codegen regressions from MT effects.

## 6. M3: correctness and fair benchmark

Worktree `/home/abc/gsim-sv-proto-m3`, branch `m3-bench`. Starts when M2 has
a T=2 binary.

- Golden checks for every T on the 200k prefix and the full image, all fields
  in G1.
- On mismatch: stop, bisect to the first cycle and signal; save the cycle
  number, signal name/value for single-thread vs MT, and the active-set
  snapshot. A design with an unexplained mismatch is abandoned.
- Fair A/B: prototype T=1/2/4/8 vs Verilator T=1/2/4/8, same image, same
  cores, interleaved 3 rounds, one simulator at a time, `taskset` sets as in
  section 3. Record wall min/median/max, user, RSS, `.text`, model source
  bytes, compile CPU time, and scaling.
- Also run the same-day Stage 2 frozen single-thread model as the T=1
  reference so G2 is measured against the same host state.
- Report any contention by re-running; never silently average a contended
  point.

## 7. Lead: merge and gate

- Merge the winning M2 branch into `mt-lead` (M3 harness on top if useful),
  rerun the full gate on `mt-lead` in an isolated window, and write
  `MT-REPORT.md` with: M1 measurements, design choice, T=2/4/8 correctness
  and speedup, prototype-vs-Verilator same-thread table, branch/commit list,
  RSS/code size, and remaining risks.
- If G2 or G3 is not met, report the measured breakdown (parallel work,
  barrier, iteration, imbalance, commit) and the next best design rather than
  hiding it behind medians.

## 8. Risks

1. **Iteration explosion**: cross-slice boundary activity may need many
   passes; the measured pass distribution decides B. Mitigation: partition
   by activation-weighted cut, not static cut.
2. **Load imbalance**: active groups may cluster in a slice even when static
   ops are balanced. Mitigation: activation-balanced partition from M1's
   recorded trace; consider interleaving groups of equal pipeline stage.
3. **Barrier + cache-line cost**: 1.51M cycles * (1-2 passes) * barrier; budget
   <= 0.2 us/cycle for T=4. If barrier cost is high, reduce passes or use a
   smaller T for low-activity phases.
4. **Data races / UB**: cross-slice fields, dirty lists, inboxes. Mitigation:
   atomics for cross-slice state, serial commit, and a TSan build on the
   prefix before the full image.
5. **T=1 regression**: the T=1 path must not be routed through MT machinery.
   Verify generated source identity and a 3-round T=1 A/B against the frozen
   Stage 2 model.
6. **Verilator MT baseline availability**: the ysyx NPC build defaults to
   `CONFIG_SIM_THREADS=1`; building 2/4/8 variants may be slow or may not
   split well. If it cannot be built, report the failure and use the
   single-thread Verilator number as the reference, clearly labeled.
7. **Host noise**: other workers (S4 on cores 6/7), background load, thermal
   throttling. Mitigation: exclusive core sets, medians, interleaved rounds,
   contention checks.

## 9. Lead validation of the new baseline (2026-12-06)

Independently regenerated on `mt-lead` after merging `7970ffd`:

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
  --groups out/eir/npc.groups.g192.json --cap 192 --activation maskor \
  --dirty-regs --out out/mtlead/base_g192
g++ -O3 -std=c++17 -I out/mtlead/base_g192 \
  out/mtlead/base_g192/model.cpp bench/npc_main.cpp -o out/mtlead/npc_base_g192
```

`model.cpp` sha `3fb68096a45b45fe087ef2925be3d3e8607437e5fda6b0c6315d7b113c82a113`,
`model.h` sha `c8fdbd920672f1249c8566d3ca5e41e3df53f6f766520ec09db89b5d31d0e1a3`.
Three full-image runs on core 3 under `bench.lock`: **5.079 / 5.087 / 5.040 s**
(user 5.006/5.054/4.995), UART sha golden, 1,510,403 cycles, good trap
`0x80003aa6`. Stats: 795 groups, 100 activity words, M 9,324, 5,201 fields,
42 inlined. This is the T=1 reference for M2/M3; M1's g320 artifacts are
superseded.
