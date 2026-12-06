# Stage 0 M2/M3 report

Date: 2026-12-05. Integrator: lead. Image:
`microbench-riscv64gc-npc.bin` sha256 `36410da9...`.

## M2 correctness: PASS

`bench/m2.sh` on the final G1 IR (pruned, 137,836 ops):

- UART: 513 bytes, sha256 `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`
- G4 checksum: `201d82f4a3363350`
- halt PC `0x80003aa6`, halt code 0
- cycles `1,510,403`
- G4 `check_npc.py`: **MATCH** against the G3 Verilator baseline.

## M3 A/B: FAIL the >2x gate

G3 `run_ab.py`, 3 interleaved runs, `taskset -c 2`, same image:

| Simulator | wall median s | min/max | user median s | speedup |
|---|---:|---:|---:|---:|
| Verilator baseline | 13.911 | 13.186/14.260 | 13.847 | 1.00x |
| GSIM | 3.161 | 2.977/3.209 | 2.954 | 4.40x |
| Stage 0 prototype | **24.844** | 24.200/25.453 | 24.787 | **0.56x** |

All three have identical UART, halt PC/code, and cycles.

Code size / memory:

| | `.text` B | model source B | runtime max RSS |
|---|---:|---:|---:|
| Verilator | 1,853,308 | 0 | ~139 MB |
| GSIM | 816,104 | 26,718,524 | n/a |
| prototype | 2,071,721 | 12,439,164 | 137 MB |

## Activity profile (prototype, cap 35)

- supernodes/groups: 5,168 (avg 31.5 ops, max 35)
- groups checked: 1,399,478,892 (~926/cycle)
- groups active: 660,048,093 (~437/cycle, 8.4% of 5,168)
- ops evaluated: 19,166,776,745 (~12,690/cycle)
- active groups / checked groups: 47.2% (52.8% skip among checked)
- ops skipped vs 137k static: **90.7%**
- effective rate: ~805M op-evaluations/s

Gating works: 90.7% of static ops are skipped, yet the model is still 1.79x
slower than Verilator and 7.86x slower than GSIM.

## Why the gap (measured, no optimization attempted)

1. **Graph is 13x GSIM's.** GSIM's FIRRTL graph is ~10,246 nodes / 1,033
   supernodes for this design; our pruned IR is 137,836 ops / 5,168 groups.
   Even at 9.3% op activity that is ~12.7k ops/cycle, versus GSIM's roughly
   ~1k active nodes/cycle. The missing lever is node-level optimization
   (DCE / constant folding / inlining / expression simplification), not
   gating.
2. **Supernode granularity amplifies activity.** 437 active groups x 31.5 ops
   = ~13.8k ops/cycle. The group DP reports `cut_edges=0`, which is
   suspicious; grouping is not cost-optimal. Smaller groups would reduce
   active ops but increase checks.
3. **Wide representation is global-lane.** G2's `GsimWide` uses 16 lanes for
   the whole 1017-bit design, so 65/71-bit values pay 16-lane work. 478 wide
   ops are correctness-first, not performance-tuned.
4. **Codegen overhead.** The prototype `.text` is 2.07 MB (vs GSIM 0.82 MB)
   and commits all 2,695 regs per cycle (full compare scan), plus 1.4B group
   checks. Per-op field/local loads/stores and branch checks dominate at
   ~805M ops/s.

## Decision

`0.56x < 1.2x` -> **stop** per the Stage 0 criteria. Do not integrate this
prototype as an opt-in backend. The result is not a correctness failure: the
model is bit-exact on the full microbench. It is a structural performance
failure caused by node count and per-node cost, which is the same lesson as
the bounded-port path: gating alone cannot overcome a 13x larger unoptimized
graph.

Preserve all branches, the IR, the generated model, and the A/B artifacts as
evidence. A future attempt would need to start from a much smaller graph
(GSIM-style node-level DCE/inlining on the Verilator AST) before measuring
gating.
