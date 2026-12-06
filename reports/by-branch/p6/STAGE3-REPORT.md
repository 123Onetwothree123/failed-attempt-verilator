# Stage 3 report: the active-work plateau

Date: 2026-12-05. Owner: lead. Base: master `793067e` (Stage 2 code freeze
`129fcea`). Lead worktree `/home/abc/gsim-sv-proto-s3lead`, branch `s3-lead`.
Status: **Gate A not met. No Stage 3 candidate beat the frozen Stage 2
model.** Stage 3's result is a measurement-driven set of negative results
that establish where this backend's plateau is, plus the tooling and cost
calibration that make the plateau reproducible.

## 1. Headline

| build | wall s | vs Verilator | vs GSIM | cycles | correctness |
|---|---:|---:|---:|---:|---|
| Verilator (same A/B) | 13.098 | 1.00x | 0.227x | 1,510,403 | golden |
| GSIM (same A/B) | 2.973 | 4.41x | 1.00x | 1,510,403 | golden |
| **Stage 2 frozen, plain `-O3`** | **6.144** | **2.132x** | 0.484x | 1,510,403 | golden |
| Gate A (`<= 4.5 s`) | | 2.84x | | | **not met** |
| Gate B (`<= 3.5 s`) | | 3.65x | | | not met |
| Stretch (`<= 2.9 s`) | | 4.40x | | | not met |
| Stage 2 PGO (appendix, Stage 2 A/B) | 4.344 | 2.96x | 0.66x | 1,510,403 | golden |

Final 3-round interleaved A/B, isolated core 2, no other job
(`bench/results/stage3/gate/`): prototype 6.144 s (6.067-6.157), Verilator
13.098 s (12.999-13.270), GSIM 2.973 s (2.941-2.997). Golden checks all pass:
200k prefix 80 B sha `1d40202d...`, full UART 513 B sha
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, code 0, good trap.

The whole host runs ~3-4% slower than at Stage 2 (Verilator 12.765 -> 13.098,
GSIM 2.871 -> 2.973, prototype 5.924 -> 6.144), so the ratio is the stable
number: 2.13-2.15x Verilator, 0.48x GSIM, unchanged by Stage 3.

Golden model: `.text` 1,410,415 B, RSS 136,468 KiB, model source 8,365,868 B,
compile 59.1 s CPU.

## 2. What Stage 3 tested

### 2.1 P1: intra-group node activity (P2 cancelled)

P1 instrumented the frozen model (`--profile-phases`, `--profile-nodes`,
`--gate-nodes`; defaults byte-identical, verified with `cmp`) and measured
what per-node activation inside a 320-op group would save.

| metric | direct seeds (optimistic) | **correct with stack locals** |
|---|---:|---:|
| A with gating, ops/cycle | 14,589 | **20,619** |
| active-op reduction | 41.8% | **17.8%** |
| mean `n_eval/n` per entry | 0.528 | **0.761** (ops-weighted 0.822) |
| entries evaluating all nodes | 23.6% | **62.1%** |
| groups with mean ratio > 0.9 | | 362 / 518 |

- The optimistic bound is **not implementable**: group-local values are stack
  locals, so a skipped producer leaves its local uninitialized and a consumer
  cannot be evaluated. Seeding must be closed under producer and consumer
  edges, which makes 62% of entries fully dirty.
- A correct measurement-only gated prototype is **80.7% slower** on the full
  image (11.017 s vs 6.096 s) and +62.5% on the prefix: per-node tests and
  ORs on the 62% full entries, `.text` +25%, model source +14.5%.
- The skippable work is **95.3% cheap ops** (mux 31.8, eq 17.5, and 15.9,
  slice 7.8, or 7.4, not 6.5, zext 5.2; arith 3.9, shift 0.4, cmp 0.4), so
  even the 17.8% would convert to much less wall.
- Phase split (full image): pre-edge settle 1.78%, commit 9.36%, **post-edge
  settle 88.85%** (instrumentation overhead 1.45%). Post-edge is the whole
  game: commit activates reg readers and the next pre-edge has 1.8%.
- Calibrated per-op cost 0.16-0.177 ns; the g-series fit is ill-conditioned
  (`corr(A,G) = -0.973`), and no semantically neutral group can be ablated
  (hot groups carry control/reg state), so the A-to-wall conversion comes
  from the prototype, not from a skip-group ablation.
- Top-output liveness: the 8 named output drivers total **5.47 ops/cycle =
  0.022% of A** (per-cycle 2.08, halt-only 1.69, unread 1.69); every driver
  is a 1-3 op slice/alias of a shared value. Lazy outputs are a no-op.

**Verdict: NO-GO.** 17.8% is below the 20% gate, and the correct prototype
regresses. P2 was cancelled; no production sub-cone code exists.

### 2.2 P3: expression algebra and wide lanes

`bench/p3_census.py` counted every candidate rewrite on the frozen EIR.

| candidate | sites | static ops removed | active-weighted | verdict |
|---|---:|---:|---:|---|
| `slice(mux)` pushdown | 7,880 | 15,801 (12.5%) | 12.5% | implemented, **wall +4.07%** |
| `mux` same-cond nesting | 26,199 | 333 | 0.26% | below 1% |
| `eq(x,const)`, `zext/sext(slice)`, const masks, unequal compares | ~12k | **0** | 0 | GCC already folds them |

`slice(mux)` pushdown cut measured A by 8.44% (25,082 -> 22,965) and model
source by 14.7%, but `.text` grew 2.83% and the isolated full NPC went
6.099 -> 6.347 s (**+4.07%**). Wide lanes: 61 wide nodes / 117 op instances,
< 1% of wall; GCC 16's C++ front end rejects `unsigned _BitInt`, so the GSIM
wide backend is not buildable here. Kept as opt-in `--passes algebra`
(default off); not merged.

### 2.3 P4: build and layout

Isolated re-tests on core 5 (3-round A/B, `wall/user ~= 1.01`):

| config | wall s | vs Verilator | vs `-O3` |
|---|---:|---:|---:|
| `-O3 -std=c++17` | 6.114 | 2.137x | - |
| `+ -fno-plt` | 6.215 | 2.122x | -0.68% |
| `+ -flto` | 6.092 | 2.144x | +0.34% (noise) |

The earlier 15-config screen was taken with several workers pinned to the
same core (`wall ~= 2 x user`); its absolute walls are invalid and are kept
only as ratios. Isolated, the screen's best configs collapse: `-fno-plt` was
a contention artifact, LTO is inside noise, `-march=native` is not portable,
and `-funroll-loops`/`-fno-exceptions` regress. **Build/layout moves <= 1%
and cannot close a 26% gate gap.** Gate build stays portable plain `-O3`.

## 3. Why the plateau is real

1. **Per-op cost is already at the floor.** 25k static ops/cycle at 0.156 ns
   is ~0.5 host cycles per op; fusion, masking and CSE have already collapsed
   the emitted code to roughly one instruction per surviving op.
2. **Active ops cannot be cut enough at the available granularity.** Per-node
   gating inside groups is the last structural idea; the correct version cuts
   only 17.8% and pays more in dispatch. Finer grouping was measured in
   Stage 2 (g35/g40/g64 all lose to g320) and Stage 3 explains why: groups
   pack connected chains, so once entered they are mostly dirty, and finer
   groups add fields, compares and entry overhead.
3. **A is not a wall proxy.** Both independent Stage 3 candidates cut A by
   8.4-17.8% and got slower, because the removed work is dominated by cheap
   ops GCC already folds and because code growth costs I-cache/layout.
4. **What remains is the execution model.** GSIM evaluates ~10x fewer
   elementary ops per cycle by giving every node its own active bit and a
   persistent field; it pays ~5x more per op and still wins 2x on this image.
   Our fused EIR deliberately removed those fields/compares, which is why it
   wins per op and loses on active work. Sub-cone tried to have both and
   failed on the stack-local closure and dispatch cost.

## 4. Lever ledger

| lever | measured effect | status |
|---|---|---|
| EIR fusion + per-op codegen (Stage 2) | 20.3 -> 5.9 s, 2.15x | frozen, kept |
| Compact dirty commit + chunk 4 (Stage 2) | 7.23 -> 5.92 s | frozen, kept |
| PGO (Stage 2, chunk-8 non-dirty) | 5.92 -> 4.34 s, 2.96x | appendix only |
| intra-group sub-cone gating | A -17.8%, wall +80.7% | **no-go** |
| expression algebra (`slice(mux)`) | A -8.44%, wall +4.07% | **rejected** |
| wide-lane `_BitInt` / narrowing | < 1% of wall | no-op |
| top-output laziness | 0.022% of A | no-op |
| build flags (noplt/LTO/native/march) | -0.7% to +0.3% | not adopted |
| smaller group caps (Stage 2) | g40/g64 slower than g320 | already known |

## 5. Correctness and reproducibility

Frozen inputs: EIR sha256 `6da3283d...`, groups `c152102b...`. Gate command:

```sh
cd /home/abc/gsim-sv-proto-s3lead
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage3/gate --dirty-regs
python3 bench/build_matrix.py --model out/stage3/gate \
    --config O3='-O3 -std=c++17' --baseline O3 --cpu 2 --rounds 3 \
    --out-root bench/results/stage3/gate
```

Raw A/B rounds and logs: `bench/results/stage3/gate/O3/ab/round-*/`.
P1/P3/P4 raw data lives under their worktrees' `bench/results/stage3/`.
All measurements used `taskset`, `flock /home/abc/gsim-probe/build.lock`,
and the result was accepted only with `wall/user < 1.15`.

## 6. Recommendation

- Keep the Stage 2 frozen model as the product point: **2.13-2.15x
  Verilator plain, 2.96x with PGO**, bit-identical. No Stage 3 candidate is
  merged.
- Do not pursue intra-group sub-cone activation, expression algebra, output
  laziness, or build-flag tuning further on this backend; each has a measured
  negative result with the cost model behind it.
- If the gap to GSIM must be closed, the only structurally untried direction
  is a different execution model (per-op persistent fields + branchless
  active-bit activation, i.e. GSIM's node model) or multi-threading with a
  Verilator MT baseline. Both are new projects, not extensions of this EIR
  backend; the Stage 1 per-op result (20.3 s) and the Stage 3 sub-cone
  prototype are the evidence against repeating the former cheaply.

## 7. Branches / worktrees

| branch | worktree | HEAD | state |
|---|---|---|---|
| `s3-lead` | `/home/abc/gsim-sv-proto-s3lead` | this report | program, harness, gate, report |
| `p1-profile` | `/home/abc/gsim-sv-proto-p1` | `477677b` | instrumentation, P1-PROFILE, no-go |
| `p3-expr` | `/home/abc/gsim-sv-proto-p3` | `c32f7b4` | census, opt-in algebra, rejected |
| `p4-build` | `/home/abc/gsim-sv-proto-p4` | `ea64f85` | build matrix, isolated re-tests |
| `p2-subcone` | `/home/abc/gsim-sv-proto-p2` | `793067e` | cancelled before implementation |

Stage 1/2 branches and worktrees are untouched. No PRs, no comments, no
force-pushes.
