# Stage 1 report: node-level reduction and codegen

Date: 2026-12-05. Owner: lead. Base: Stage 0 `bbb7fc7`.
Status: **Gate 2 not met; Gate 1 met only on the unit-corrected metric.**
This is an interim/final report; numbers marked (1 run) still need the final
3-round A/B when the candidate is frozen.

## 1. Headline

| item | Stage 0 | Stage 1 candidate | change |
|---|---:|---:|---:|
| flat primitive ops F | 137,836 | 98,475 | -28.5% |
| materialized nodes M | 15,510 | 16,672 | +7.5% |
| cross-group edges C | 67,650 | 47,592 | -29.7% |
| groups (cap 35) | 4,698 | 3,580 | -23.8% |
| active ops/cycle A | 12,690 | 10,189 | -19.7% |
| `.text` | 2,071,721 B | 1,557,096 B | -24.8% |
| model source | 12.44 MB | 9.19 MB | -26% |
| wall (full NPC, 3-run A/B) | 24.844 s | **20.345 s** | 1.22x |
| speedup vs Verilator | 0.56x | **0.64x** | |
| correctness | PASS | PASS | |

Gate 2 (`>2x`, wall <6.95 s) is **not met**. The candidate is below the 1.2x
stop threshold, so per the Stage 0/1 criteria the backend is not integrated as
a product and the negative result is recorded.

Final 3-run interleaved A/B (taskset -c 2, same image):

| Simulator | Wall median s | min/max | Speedup | Cycles | UART |
|---|---:|---:|---:|---:|---|
| Verilator | 13.059 | 12.845/13.113 | 1.00x | 1,510,403 | correct |
| GSIM | 2.882 | 2.875/2.907 | 4.53x | 1,510,403 | correct |
| Stage 1 prototype | **20.345** | 20.168/20.460 | **0.64x** | 1,510,403 | correct |

The prototype is 1.22x faster than Stage 0 (24.844 s -> 20.345 s); the host's
Verilator also improved (13.911 -> 13.059 s), so the relative speedup moved
from 0.56x to 0.64x.

## 2. What was done

### 2.1 Unit correction (the main finding)

Stage 0 compared 137,836 *primitive ops* with GSIM's 10,246 *materialized
nodes*. The census shows the comparable counts are 15,510 materialized values
at Stage 0 and 24,063 variables versus GSIM's 10,246 nodes. The 137k stream is
GSIM `ENode`-level arithmetic, most of it single-use expression trees.

Consequences:
- DCE alone removes only 7-9 ops; the graph is not dead code.
- 71,526 ops are 1 bit wide, 49,776 are 2-8 bits; the cost is per-op overhead,
  not wide arithmetic.
- The flat-op target "<20k" is not reachable for a flat primitive IR without
  encoding expressions; the meaningful target is M <20k, which is met
  (16,672), but making codegen *use* M instead of materializing all F is the
  hard part.

### 2.2 N1: algebraic reduction + CSE + DCE (`n1-reduce`)

- `fold`/`simplify`: constant folding, identities, slice/concat/zext/sext/mux
  canonicalization.
- `cse`: structural CSE; 39,095 redirected instances, 11,747 exact duplicates.
- `dce`: removes redirected/dead ops and unused vars.
- Result: 137,836 -> **98,475** ops, 23,013 vars, C 67,650 -> 51,786 with the
  Stage 0 grouping, wide ops 478 -> 280, `.text` 2.07 -> 1.53 MB.
- Full NPC correctness: PASS (513 B UART, checksum, halt, 1,510,403 cycles).
- Wall: **21.72 s** on the full image (vs 24.17 s baseline, 1 run), 0.64x.
- Per-pass: fold/simplify rewrite in place; CSE creates the redirects; DCE
  removes them. CSE+DCE is the dominant contributor.

### 2.3 N3: grouping (`gen/group.py`, integrated)

- The Stage 0 DP cost was identically zero (`incoming_from` used successor
  groups), so `cut_edges=0` was fake and the grouping was arbitrary packing.
- N3 replaced it with a real cut-edge objective, a check/amplification term,
  a topological assertion, and a boundary-refinement pass.
- On N1's IR this yields 3,580 groups (avg 27.3), C = **47,592** (real),
  full NPC PASS, and **20.345 s** (3-run A/B median) with the Stage 0
  codegen; the single-run harness number was 20.128 s. Integrated on
  `master` as b33d50d. A=10,189 ops/cycle, G=762 checked / 366 active,
  `.text` 1,557,096 B, model 9.19 MB, RSS 136.8 MB.

### 2.4 N2: patterns, bit level, cost model (`n2-expr`)

- `patterns`: one-hot, eq(concat/zext/slice), shift+slice, mux/concat rules.
  On N1's IR these fire rarely; F changes by <100 ops. The big remaining
  patterns are `slice(mux)` (12,807), `zext(slice)` (11,867), `mux(const,mux)`
  (11,209), `eq(const)` (14,037).
- `bits`: used-bits propagation and wide narrowing. It narrows wide >64 from
  280 to 236 and >128 from 39 to 19, but the composed pipeline **breaks the
  NPC at boot** (0 UART bytes at 2M cycles) and is not accepted. The pass is
  marked experimental; the bug is recorded for the next attempt.
- `cost.py`: inline/extract model used by N3; its default is conservative but
  the fusion experiment below did not produce a validated win.

### 2.5 N3: codegen (`n3-codegen`) -- negative so far

The 375e0c1 codegen (64-bit active words, ctz settle, dirty-register commit,
single-use value fusion, per-value wide lanes) produces a model that **does not
boot**: PC stuck at `0x80000000`, `commit=0`, `trap=0`, profile 12.2 active
groups/cycle and 348 ops/cycle at 200k cycles. Ablations:
- fusion disabled: still dead;
- dirty commit disabled: still dead;
- global 16-lane wide values: still dead;
- **master codegen + N3 grouping: PASS 20.28 s**.

So the regression is in the 64-bit/ctz settle or a bundled emission change, not
in the grouping/fusion/wide-lane ideas. A fusion-only model was not validated
before the timebox; the negative result is preserved.

## 3. Gate assessment

- **Gate 1 (IR <20k ops):** flat F = 98,475, **not met**. On the GSIM-comparable
  materialized-node metric M = 16,672, **met**, but codegen does not yet
  exploit it (it materializes all flat ops). This is the unit correction above.
- **Gate 2 (>2x Verilator):** not met. Candidate ~20.3 s vs 6.95 s target
  (~0.68x). The gap breakdown:
  - A is ~10,400 ops/cycle; graph reduction cut it 18% and wall 10%.
  - Per-op cost is ~1.3-1.4 ns (~4 cycles); GSIM achieves roughly 1 cycle/op
    with fused expression trees.
  - The missing lever is a *working* fusion/lazy-mux codegen (or a much smaller
    active cone), not more flat DCE. The attempted fusion broke scheduling and
    was not validated in time.

## 4. Reproduce

```sh
# N1 IR from the Stage 0 M2 IR
python3 -m gen.opt.run_opt --ir out/m2/npc.ir.json \
    --out out/stage1/npc-n1.ir.json --passes fold,simplify,cse,alias,dce

# full NPC with master codegen + N3 grouping
python3 bench/stage1.py --workspace . --ir out/stage1/npc-n1.ir.json \
    --out out/stage1/candidate --cap 35 --rounds 1
```

Final 3-round A/B artifacts: `bench/results/stage1/` (filled when frozen).

## 5. Recommendation

Stop per the <1.2x criterion. The backend is bit-exact and the graph is 28%
smaller, but per-op cost and a failed fusion/codegen attempt leave it at
~0.68x. A future attempt should start from GSIM-style node/expression-tree IR
(fusion as the IR contract), not from flat primitive ops, and must validate a
200k-cycle UART prefix before any full run.

## 6. Stage 2 handoff

See `STAGE2-HANDOFF.md` for the frozen point (`f98969a`), the
measurable gap, the required expression-tree IR direction, and the validation
protocol. Stage 2 starts from that commit; the Stage 1 branches/worktrees are
kept as evidence.
