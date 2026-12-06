# N3 STATUS -- codegen/runtime

State: **frozen for the final A/B**. Branch `n3-codegen`, pushed.

Base IR: `/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json`
(sha256 `c3ac11c2ed6d8b1a2607e8f35127b5e6bfad491ca545f56228dd1f41ba7c5933`,
F = 98,475 ops). Worktree copy: `out/npc-n1.ir.json`.

## Final configuration

- `gen/group.py`: real cut-edge DP cost, boundary refinement, packing weights
  `DP_W_CUT=100 DP_W_CHECK=20 DP_W_AMP=0 DP_W_BOUND=10`. The amplification
  weight defaults to zero because the measured cap-35 wall was worse with it.
  Topological order is asserted after both `_dp` and `_refine`.
- `gen/codegen.py`: 8-bit active words with the per-bit chain (the 64-bit
  ctz/switch variant is implemented but measured slower and disabled),
  same-group single-use fusion with lazy `?:` mux arms, dirty-register commit,
  per-value wide lanes (`GsimWideT<lanes>`; 129..192 bits use 3 lanes, the
  1017-bit queue uses 16).
- Mux-chain `switch` experiment: implemented, `_ENABLE_CHAINS = False`, not
  validated on the full NPC, not shipped in the default path.

## Exact commands

```sh
# codegen + compile + full NPC on the N1 IR (cap 35)
python3 -m gen.codegen --ir out/npc-n1.ir.json --out <dir> --max-supernode 35
g++ -O3 -std=c++17 -I <dir> <dir>/model.cpp bench/npc_main.cpp -o <dir>/npc
flock /home/abc/gsim-probe/build.lock <dir>/npc \
  /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin

# N4 evaluator
python3 /home/abc/gsim-sv-proto-n4/bench/stage1.py \
  --workspace /home/abc/gsim-sv-proto-n3 \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/stage1/fuse-fixed --cap 35 --rounds 1

# correctness
python3 tests/run_all.py
python3 tests/diff/run_diff.py --no-g1-g2
python3 tests/gen/test_fusion.py
```

## Correctness evidence

- `tests/run_all.py`: **PASS**, 13 fixtures, off/on (cap 1 and 35).
- `tests/diff/run_diff.py --no-g1-g2`: **PASSED 13/13 cases**.
- `tests/gen/test_fusion.py`: PASS (shared value stays materialized, single-use
  chain inlined, lazy mux; wide lanes 3 vs 16).
- Full NPC on the N1 IR, cap 35: UART 513 B sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  halt PC `0x80003aa6`, 1,510,403 cycles. Also reproduced at 2M bounded cycles
  before the freeze.

Root cause of the earlier dead model: `active_.fill(0xFF)` only sets the low 8
bits of each word once the active word is 64-bit. Fixed by initializing all
bits; the 64-bit variant then ran correctly, but it is still slower.

## Before/after metrics (N1 IR, cap 35)

| config | wall s | A | G checked/active | .text B |
|---|---:|---:|---:|---:|
| integrated reference: N1 IR + group.py + Stage 0 codegen | 20.128 | 10,189 | 762/366 | 1,557,096 |
| **final: 8-bit active + fusion + dirty commit + per-value wide** | **18.138** | **10,189** | **762/366** | **2,029,764** |
| 8-bit active + fusion, no dirty commit | 19.372 | 10,189 | 762/366 | 1,697,436 |
| 8-bit active, no fusion, no dirty commit | 19.782 | 10,189 | 762/366 | 1,707,865 |
| 64-bit active + ctz + fusion + dirty commit | 22.429 | 10,189 | 762/366 | 2,046,508 |
| 64-bit active + ctz, no fusion, no dirty commit | 22.715 | 10,189 | 762/366 | 1,710,817 |

The lead's independent measurement of the final tree is 19.348 s (taskset -c 2);
my in-lock runs are 18.138 s (non-profile) and 17.738 s (profile build). A and G
are set by the grouping, so they are identical across codegen variants; the
fusion gain is real executed-work reduction (lazy mux arms), not a lower
profile A.

Fusion on the N1 IR at cap 35: groups 3,580, cut edges 47,581,
`n_materialized` 7,992, `n_inlined` 77,211, `n_fields` 12,648, model.cpp
8,098,363 B. Compile `-O3` takes about 80-85 s per model at this cap; max RSS
was not measured (the box has no `/usr/bin/time`).

## Cap matrix

| cap | IR | wall s | A | G checked/active | .text B |
|---:|---|---:|---:|---:|---:|
| 35 | stage0, weighted grouping | 25.902 | 11,154 | 1,236/585 | 2,220,219 |
| 35 | N1, final grouping | 18.138 | 10,189 | 762/366 | 2,029,764 |

Caps 24/16/12/8 were queued but cancelled when the tree was frozen: the cap-35
point already showed that shrinking groups raises active-group calls and code
size faster than it lowers A, and the lead directed not to tune toward small
caps. No numbers are claimed for them.

## Blockers

None. The mux-chain switch is unvalidated and disabled; the cap matrix below
35 is incomplete by decision.

## Next step

Lead runs the final A/B on `n3-codegen` (frozen commit). Optional follow-up:
validate the chain absorption on a bounded 2M-cycle run before re-enabling it.
