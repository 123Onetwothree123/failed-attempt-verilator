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
| GSIM (no MT) | 2.870 | 4.45x | 1,510,403 | golden |
| **Stage 4b frozen (`maskor` + g192)** | **5.024** | **2.540x** | 1,510,403 | golden |
| Stage 4 maskor + g320 (b033698) | 5.2517 | 2.397x | 1,510,403 | golden |
| Stage 2 frozen (historical) | 5.852 | 2.154x | 1,510,403 | golden |
| Stage 2 PGO (historical) | 4.344 | 2.96x | 1,510,403 | golden |

The MT work targets **maskor + g192** (795 groups, C 24,553, A 21,549.8,
G 266.0/136.5). The g320 trace/DAG/partition from early M1 is superseded; K
must be re-scanned on g192 with maskor-calibrated costs. Verilator MT T=4 is
7.01 s (corrected, 4 dedicated cores; T=2 9.68 s, T=8 6.97 s, no gain over
T=4). The first Verilator MT build silently used `--threads 3` because
`taskset -c 3,4,5 make` clamps `NPROC_MAX`; that bug is fixed by building with
`NPROC_MAX=24` and verifying the Verilator command line.

Gate:

- **G1** T=2/4/8 bit-identical: UART 513 B sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0, cycles
  1,510,403, good trap; 200k prefix 80 B sha
  `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- **G2** T=4 wall <= 3.4 s (>= 1.8x vs the same-day T=1 build of the same
  generator).
- **G3** T=4 wall <= Verilator `--threads 4` on the same image, same cores,
  interleaved 3 rounds.
- **Stretch** T=4 <= GSIM single-thread 2.97 s.
- **Stop rule**: if the best design reaches < 1.3x at T=4, stop and report
  "synchronization cost > benefit" with the measured breakdown; do not keep
  tuning.

Time box: 4-5 days. Correctness is not negotiable; a mismatch that cannot be
localized to the first cycle/signal is a hard stop for that design.

## 1. Frozen facts that constrain the design

- 518 groups, average 249.5 ops, max 320, group ids are topological; group
  `a` feeds only groups `b >= a`.
- `active_` is one bit per group in 8-bit words; a settle pass walks groups in
  id order. Within a pass, a field change sets the consumer bit; because the
  order is topological, one pass is normally enough. **Must be measured.**
- Phase split of the 6.144 s full run: pre-edge settle 1.78%, commit 9.36%,
  post-edge settle 88.85%, instrumentation 1.45%. Parallelizing only the
  post-edge settle already addresses 89% of the wall.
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

### 1.1 Lead preliminary DAG measurement (verify in M1)

Quick static analysis of `out/eir/npc.eir.json` + `npc.groups.g320.json`
(3105 cross-group producer-consumer dependencies, not the 23,092 leaf-edge
count):

- 90 topological levels (max level 89). Levels are thin: 1-24 groups, most
  levels < 10 active candidates; levels 19-27 are single-group chains.
- Wide levels are 43-50 (15-24 groups, 3.7k-6.7k static ops).
- 1 weakly connected component, so option C (independent components) has no
  parallelism on this design.
- Max fanout 159 (group 135), max fan-in 26 (group 45).

**Consequence**: a pure level-synchronous scheme (option A) needs ~90 barriers
per settle phase, i.e. ~180 barriers/cycle. At even 50 ns/barrier that is
~13.6 s of barrier time on 1.51M cycles. A is expected dead on this DAG; M1
must confirm with measured barrier cost and wave-merging analysis before
discarding it.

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

Selection (2026-12-06 update): **B with a block-cyclic owner map**, not the
static contiguous split. The contiguous activation-balanced partition leaves
at least one slice idle on 77.5% of cycles and predicts 1.32x at T=4
(pre-elided); block-cyclic K=32 (runs of 32 groups round-robin over the T
slices) cuts per-cycle max/mean from 1.71 to 1.42, removes idle slices, and
predicts **1.70x at T=4** (3.60 s) for K=32, with T=2 K=4 at 1.45x and T=8
K=32 at 1.51x. The cost is 3,169 cross-slice fields (vs 1,925) and 142
cross-slice activations/phase (vs 101); the wall model does not charge
cache-line traffic, so 1.70x is an upper bound. G2 (3.40 s) is ~0.2 s away;
G3 is comfortably met (3.60 s vs Verilator 7.01 s). M1 must still confirm the
T=4 dedicated-core barrier (<= 262 ns for 1.6x).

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
