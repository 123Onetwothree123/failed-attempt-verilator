# Stage 2 handoff (from Stage 1)

Frozen Stage 1 **code** point: **`f98969a`** on `master` (pushed to
`origin/master`). This handoff is the docs-only commit on top of it
(`6e7a5d3`); Stage 2 may branch from `f98969a` and cherry-pick the docs, or
branch from `6e7a5d3` (no code difference). Do not rewrite the Stage 1
branches/worktrees; they are evidence.

## 1. Where Stage 1 ended

| metric | Stage 0 | Stage 1 frozen candidate |
|---|---:|---:|
| flat primitive ops F | 137,836 | 98,475 |
| materialized nodes M | 15,510 | 16,672 |
| cross-group edges C | 67,650 | 47,592 |
| groups / avg ops | 4,698 / 29.2 | 3,580 / 27.3 |
| A (ops/cycle) | 12,690 | 10,189 |
| G checked/active per cycle | 926 / 437 | 762 / 366 |
| `.text` | 2,071,721 B | 1,557,096 B |
| model source | 12.44 MB | 9.19 MB |
| wall, 3-run A/B | 24.844 s | **20.345 s** |
| speedup vs Verilator | 0.56x | **0.64x** |

Final A/B (taskset -c 2, same image, 3 interleaved rounds): Verilator
**13.059 s**, GSIM **2.882 s (4.53x)**, prototype **20.345 s (0.64x)**.
All three bit-identical: UART 513 B sha `0a299bbf...`, checksum
`201d82f4a3363350`, halt PC `0x80003aa6`, cycles 1,510,403.
Artifacts: `bench/results/stage1/candidate-3round/`.

Gate 1: flat F did **not** reach <20k; M did (16,672). The original target
mixed GSIM's materialized-node count with our primitive-op count.
Gate 2: **not met** (0.64x vs >2x). Stop per the <1.2x criterion.

## 2. What to carry forward

- **N1 IR reduction** (`gen/opt/`, branch `n1-reduce` @ `d80d383`): fold,
  simplify, CSE, alias, DCE. On the Stage 0 M2 IR it gives
  `out/stage1/npc-n1.ir.json` (98,475 ops) and is full-NPC correct. CSE+DCE is
  the dominant contributor; fold/simplify create the redirects. Artifact and
  per-pass table in N1's `STATUS.md`.
- **N3 grouping** (`gen/group.py`, integrated at `b33d50d`): real cut-edge DP
  with a topological assertion and boundary refinement. 3,580 groups,
  C=47,592; worth ~7% over the Stage 0 arbitrary packing.
- **N4 harness** (`bench/stage1.py`, `stage1_check.py`, `stage1_compare.py`,
  branch `n4-bench` @ `4262e14`): one-command codegen/compile/full-image run,
  golden checks, A/G profile, 3-round A/B, 300 s prototype timeout that kills
  the process tree. Reuse it unchanged.
- **Golden values and image**: see `bench/stage1.py` and `M2-M3-REPORT.md`.

## 3. Why it is still slow (the Stage 2 problem)

1. **Flat primitive-op IR + per-op materialization.** The 98k ops are
   `ENode`-level arithmetic; codegen materializes every op (local or field)
   unless a fusion experiment is on. GSIM's 10,246 "nodes" are materialized
   values with expression trees. This unit mismatch is the central finding.
2. **Per-op cost ~1.3-1.4 ns (~4 cycles)** at -O3, versus GSIM roughly
   ~1 cycle per primitive expression op. A alone cannot close a 3x gap:
   reducing F by 28% only moved wall by ~10%.
3. **Activity is near its floor** for this graph: ~10k active ops/cycle,
   ~10.6% of static ops, similar to GSIM's activity fraction. Smaller groups
   raised active-group calls and were slower; larger/refined grouping gave
   only a few percent.
4. **The failed fusion experiment:** N3's 375e0c1 codegen (64-bit active
   words, dirty commit, single-use value fusion, per-value wide lanes) first
   produced a non-booting model because `active_.fill(0xFF)` initialized only
   8 of 64 bits (fixed in `34606e6`). After reverting to 8-bit active words,
   fusion + dirty commit does boot and run the full image at **19.348 s**
   (single run, correct UART/halt), i.e. ~5% better than the frozen
   candidate. It is **not** in the final 3-run A/B and not merged; the
   uncommitted N3 worktree has it. It is a small win, not a step change.
5. **N2's `bits` width narrowing is not shippable:** every variant fails to
   boot the NPC (0 UART bytes at 2M cycles), including patterns-only
   composition. `patterns` alone is near-neutral (<100 ops on N1's IR).
   Keep `n2-expr` as an experimental branch; do not merge `bits` into main.

## 4. Required Stage 2 direction

Do **not** start from flat primitive ops plus a codegen-side fusion flag.
Make the expression tree the IR contract:

- Introduce an IR level where a **node is a materialized value** and its
  single-use primitive cone is an explicit expression tree (GSIM `Node` +
  `ENode`). CSE/shared values become their own nodes; registers/memories/top
  outputs are roots. This makes "M <20k" the actual IR size and lets codegen
  emit straight-line expressions instead of 98k statements.
- Reuse N1's algebraic rules inside the expression-tree builder (constant
  folding, slice/zext/mux canonicalization, CSE), and N3's grouping on the node
  graph. Keep the v1 JSON as an *input* format; add the tree IR as a derived
  v2 layer.
- Attack per-op cost directly: fused C++ expressions, lazy `mux` (verify GCC
  uses branches, not `cmov`, for field arms), and a `switch`/table form for
  `mux(eq(sel,k), ...)` chains. Measure the generated assembly, not only IR
  counts.
- Keep the top-level gating/commit model; it is correct. The commit scan and
  group checks are not the dominant cost (wall tracks A x per-op cost).

## 5. Validation protocol (learned the hard way)

- **200k-cycle UART prefix first**, then the full 1.5M. The old model prints
  UART by 200k; 0 bytes is a hard failure. A non-booting model at 2M
  cycles/sec looks like a "hang" only because `npc_main` waits for a trap.
- Wrap every model run in `timeout` (300 s max) and every lock acquisition in
  `flock -w`; a hung model must not hold `build.lock`. `bench/stage1.py`
  already does this.
- Run tests/fixtures before any full image; run the full 3-round A/B only for a
  frozen candidate.
- Check `free -g` (<6 GB stop), builds `-j2`, one NPC run at a time.

## 6. Branch / worktree inventory

| branch | HEAD | state |
|---|---|---|
| `master` | `f98969a` | frozen Stage 1, pushed |
| `n1-reduce` | `d80d383` | complete: passes + tests + census |
| `n4-bench` | `4262e14` | complete: harness + timeout fix |
| `n3-codegen` | `3471f25` | grouping + 64-bit/fusion history; 8-bit fusion variant committed as WIP, full NPC 19.348 s single run, fixture tests pending |
| `n2-expr` | `6bc65d8` | patterns/cost/bits committed as WIP; `bits` does not boot, not accepted |

Do not delete these branches or worktrees. Stage 2 branches from `f98969a`.

## 7. Known traps / fixes

- 64-bit active words: initialize with `~uint64_t(0)`, never `0xFF`.
  `settle` masks must drop bits <= current or a backward bit loops forever.
- `slice(slice)`: guard `lsb + width <= inner.width`; bits past an operand
  width are zero.
- `_normalize_drivers`: sort key must handle `dst: None`
  (`(dst is None, dst or 0)`).
- Do not nest `flock`; `run_diff.py` takes the lock itself.
- Reuse `bench/stage1.py` from any workspace with `--workspace <repo>`.
- Final artifacts are in `bench/results/stage1/` and `out/stage1/`.
