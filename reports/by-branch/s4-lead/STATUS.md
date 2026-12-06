# Stage 2 final status (frozen)

Frozen: 2026-12-05. Code point `master` @ `129fcea`; this docs/status commit
follows on top. Stage 2 is frozen; no new optimization, workers, or A/B runs.

## Gate 2: PASS (plain `-O3`, 2.15x)

Full NPC, same image, `taskset -c 2`, 3 interleaved rounds:

| simulator | wall median s | min/max s | speedup | cycles | UART |
|---|---:|---:|---:|---:|---|
| Verilator | 12.765 | 12.760/12.887 | 1.00x | 1,510,403 | correct |
| GSIM | 2.871 | 2.864/2.887 | 4.45x | 1,510,403 | correct |
| **Stage 2 plain** | **5.924** | 5.910/5.935 | **2.15x** | 1,510,403 | correct |
| Stage 2 PGO (extra) | 4.344 | 4.319/4.382 | 2.96x | 1,510,403 | correct |

Correctness (all runs): UART 513 B sha256
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0, 1,510,403
cycles, good trap. 200k UART prefix: 80 B, byte-identical, 0.856 s.

## Gate 1: IR/prefix/C met, A missed

| item | result | verdict |
|---|---:|---|
| EIR M (nodes+sinks) | 9,324 | PASS (<=12k, target ~10k) |
| 200k UART prefix | 80 B exact | PASS |
| C (E3 unique cut edges) | 23,092 | PASS (<30k) |
| A | 25,082 ops/cycle | FAIL (<=3k target) |
| codegen boot / full NPC | PASS | PASS |

Final model: F=126,536 tree instances, M=9,324 (M_comb 6,601, M_state 2,717,
R 2,707, sinks 6), 518 groups (cap 35 nodes / 320 ops), `.text` 1,410,415 B,
model source 8,365,868 B, max RSS 136,436 KiB, G=194.7 checked / 103.7 active.

## Remaining gap

- **A did not fall; it rose.** Stage 1 A=10,189, Stage 2 A=25,082 (2.46x).
  Fusion cut the wall/A per-op proxy from ~1.32 ns to ~0.16 ns (about 8x),
  which is the whole win. The NPC's node activity is high, and inlining shared
  values adds recomputation, so node-level fusion is a per-op-cost transform,
  not an active-work reduction.
- **vs GSIM**: GSIM is 2.871 s (4.45x); the prototype is 5.924 s (2.15x), i.e.
  2.06x slower than GSIM. Closing that would need active-work reduction
  (single-pass edge / node-level DCE / bit-level narrowing / further codegen),
  not more grouping. Grouping plateaued at g192-g320; smaller groups, low-F/
  high-M builders, local CSE and the old switch dirty commit were all measured
  losses.
- PGO reaches 4.344 s (2.96x), but the profile is workload-specific (trained
  on the first 200k cycles of the same image); the 2.15x out-of-the-box result
  does not depend on it.

## Artifacts (mainline paths)

- `/home/abc/gsim-sv-proto/STAGE2-REPORT.md`
- `/home/abc/gsim-sv-proto/docs/EIR.md`, `STAGE2-PROGRAM.md`
- `/home/abc/gsim-sv-proto/out/eir/npc.eir.json` (sha `6da3283d...`)
- `/home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json` (sha `c152102b...`)
- `/home/abc/gsim-sv-proto/out/stage2/final/model_plain/`, `npc_plain2`,
  `npc_pgo`
- `/home/abc/gsim-sv-proto/bench/results/stage2/final-stage2/` (plain A/B,
  raw rounds)
- `/home/abc/gsim-sv-proto/bench/results/stage2/final-ab/` (PGO A/B)
- `/home/abc/gsim-sv-proto/bench/results/stage2/final-ab-plain/` (manual plain)

## Branches / HEADs (pushed)

| branch | HEAD | state |
|---|---|---|
| `master` (mainline) | `129fcea` + docs | frozen Stage 2 |
| `s2-lead` | `129fcea` | integration mirror |
| `e1-eir` | `f919d66` | EIR schema/build/flatten/census |
| `e2-codegen` | `f6b9511` | fused codegen, compact dirty |
| `e3-opt` | `fef3b79` | grouping + opt |
| `e4-bench` | `4de4360` | Stage 2 harness |

Stage 1 branches/worktrees are untouched.

## Tests

- `tests/run_all.py`: PASS 13 fixtures on mainline after the merge.
- `tests/eir/run_tests.py`: 13 fixtures x policies/caps PASS (E1).
- `tests/eir_codegen/run_tests.py --e1-fixtures --dirty-regs --cse-max-ops 0`:
  14/14 PASS (E2).
- `tests/eir_opt/test_group.py` + `test_opt.py`: 17 tests PASS (E3).
- `bench/stage2_check.py bench/results/stage2/final-stage2`: PASS (131 checks).
