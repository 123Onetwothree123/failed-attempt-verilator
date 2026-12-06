# Stage 2 report: expression-tree IR and fused codegen

Date: 2026-12-05. Owner: lead. Base: Stage 1 `f98969a` (docs `5a29f9c`).
Status: **Gate 2 met with the plain `-O3` build (2.15x Verilator); a PGO build
reaches 2.96x. Gate 1's IR/size/prefix gates are met; its A target is not.**
Frozen: code point `129fcea`; this docs/status commit follows on top. No new
optimization, workers, or A/B runs.

## 1. Headline

| item | Stage 1 frozen | Stage 2 | change |
|---|---:|---:|---:|
| flat primitive ops F | 98,475 | 126,536 (tree instances) | +28% |
| materialized nodes M | 16,672 | **9,324** | -44% |
| cross-group edges C | 47,592 | **23,092** | -51% |
| groups | 3,580 | 518 | |
| active ops/cycle A | 10,189 | 25,082 | +146% |
| groups checked/active | 762 / 366 | 195 / 104 | |
| `.text` | 1,557,096 B | **1,410,415 B** | -9% |
| model source | 9.19 MB | 8.37 MB | -9% |
| full NPC wall | 20.345 s | **5.924 s** | **3.43x** |
| speedup vs Verilator | 0.64x | **2.15x** | |

Final 3-round interleaved A/B (`taskset -c 2`, same image, plain `-O3`):

| simulator | wall median s | min/max s | speedup | cycles | UART |
|---|---:|---:|---:|---:|---|
| Verilator | 12.765 | 12.760/12.887 | 1.00x | 1,510,403 | correct |
| GSIM | 2.871 | 2.864/2.887 | 4.45x | 1,510,403 | correct |
| Stage 2 prototype | **5.924** | 5.910/5.935 | **2.15x** | 1,510,403 | correct |

A profile-guided build (PGO trained on the first 200k cycles, then the full
image) reaches **4.344 s median = 2.96x** in a separate 3-round A/B. PGO is an
additional build optimization, not required for Gate 2; details in section 6.

Correctness (all three simulators, all rounds): UART 513 B sha256
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0,
1,510,403 cycles, good trap. The 200k UART prefix is byte-identical (80 B,
sha `1d40202d...`).

## 2. EIR and the final model

Frozen contract: `docs/EIR.md`. A node is a materialized value and its
single-use primitive cone is an explicit expression tree; input/reg reads are
shared state nodes; `reg_next` is the reg node's next-state tree; memory reads
and side effects are explicit. An expression tree is indivisible for grouping.

Final EIR from the Stage 1 N1 IR (`out/eir/npc.eir.json`, sha
`6da3283d...`), policy `cost` (budget 6, fanout cap 8, max tree 64):

| metric | value |
|---|---:|
| M (nodes + sinks) | **9,324** |
| M_comb / M_state / R / M_sink | 6,601 / 2,717 / 2,707 / 6 |
| F (primitive tree instances) | 126,536 |
| extra inline instances | 34,118 |
| max tree ops / depth | 64 / 38 |
| groups (cap 35 nodes, cap 320 ops) | 518 |
| avg / max ops per group | 249.5 / 320 |
| C (E3 unique cut edges) | **23,092** |
| C (E2 leaf-edge count) | 36,144 |
| n_fields / n_inlined | 4,332 / 74 |

Profile on the full image: A = 25,082 primitive ops/cycle, G = 194.7 checked /
103.7 active per cycle. `.text` 1,410,415 B, model source 8,365,868 B, max RSS
136,436 KiB.

## 3. Gate assessment

**Gate 1**

- EIR `M <= 12,000`: **PASS** (9,324; target ~10,000).
- 200k UART prefix byte-identical: **PASS** (80 B, nonzero, exact prefix).
- `C < 30,000`: **PASS** (23,092 with E3 grouping).
- `A <= 3,000`: **FAIL** (25,082). This target assumed fusion would shrink the
  active op count. It did not: the NPC's node activity is high, and inlining
  shared values raises F. The win is per-op cost, not active work (section 5).

**Gate 2**

- Full NPC **>2x Verilator**: **PASS** at **2.15x** with plain `-O3`, and
  **2.96x** with PGO. Correctness bit-identical, 3 interleaved rounds.

Per the Stage 1 stop rule (`>2x`), Stage 2 does not stop; the EIR backend is a
validated positive result.

## 4. What was built

- **E1 (`e1-eir`, f919d66)**: `gen/eir/schema.py`, `build.py`, `flatten.py`,
  `census.py`; v1 -> EIR -> v1 equivalence. EIR builder handles the four
  output-alias drivers (`var`/`slice` with `dst` mismatch), shared state
  nodes, top-output roots, multi-use inline/extract and a bounded tree size.
  Fixture equivalence PASS (13 fixtures x policies none/cheap/cost); a
  2,000-cycle NPC build -> flatten -> `gen/interp.py` trace comparison PASS
  (top outputs, all 2,707 regs, all memories, side effects, finish).
- **E2 (`e2-codegen`, f6b9511)**: `gen/eir/codegen.py` + `rt/helpers.inc`.
  Straight-line fused expressions, 8-bit active words, group bodies inline in
  17 `settle_cN` functions (chunk 4 words), per-value width classes
  (`uint64_t` / `__int128` / exact-lane wide), compact per-class dirty reg
  commit, ABI-compatible `GsimModel`, 14 fixture tests PASS.
- **E3 (`e3-opt`, fef3b79)**: `gen/eir/group.py` (hard contraction, prefix DP
  on real cut edges with check/amplification terms, refinement) and
  `gen/eir/opt.py` (constant folding, identities, slice/zext/mux
  canonicalization, node CSE, extraction, DCE). Official groups g24..g384;
  `g320.json` is the final grouping. 17 tests green.
- **E4 (`e4-bench`, 4de4360)**: `bench/stage2.py` (200k prefix mode, full
  golden checks, 3-round A/B, timeout/process-tree kill, RSS) on top of the
  Stage 1 harness; base Stage 1 reproduction PASS.

## 5. Why it is fast, and what did not work

Stage 1's diagnosis was per-op cost ~1.3 ns (~4 host cycles/op). The EIR codegen
removes per-op locals/fields and per-group function calls and emits fused
straight-line C++. On the final model, the wall/A proxy is
`5.924 s / (25,082 x 1,510,403) = 0.16 ns/op`, about 8x better than Stage 1,
while A is 2.5x higher. Net wall: 20.345 -> 5.924 s (3.43x).

Fusion is therefore a **per-op-cost transform, not an active-work reduction**.
The NPC's node-level activity is high; a fused node changes often. This
corrects the Stage 2 hypothesis that node granularity would cut A by ~3x.

Negative results, all measured:

- **Smaller groups lose**: prefix g40 1.365 s, g64 1.186 s, g128 1.106 s,
  g192 1.032 s, g256 1.046 s, g320 0.989 s. Larger groups reduce checks and
  improve layout; the curve plateaus at g192-g320.
- **Low-F/high-M builders lose**: b2f2 (M 14,954, F 94,769) prefix 1.43 s with
  g256; `none` (M 16,844, F 92,418) 1.57 s. Extra fields/activating nodes cost
  more than the removed static ops.
- **Local CSE loses**: 12.9k ops nominally saved, prefix 1.12 s vs 1.05 s.
  GCC already CSEs the cheap cross-statement duplicates; explicit locals raise
  pressure. Disabled by default.
- **Old switch-based dirty commit loses**: 1.63 s prefix. The compact
  per-class dirty list is the win: full 7.23 -> 5.92 s.
- **PGO on the dirty/chunk4 model** is 4.84 s, worse than PGO on the
  chunk8/non-dirty model (4.33 s). PGO and chunking interact.

## 6. PGO build (additional)

Plain `-O3` is the primary result. A profile-guided build of the
chunk8/non-dirty g320 model, trained on the first 200k cycles of the image,
runs the full image in **4.344 s median** (2.96x Verilator), bit-identical.
This is a code-layout/branch optimization; it is reported separately because
the profile is workload-specific. Reproduce:

```sh
# profile-generate build, train on the 200k prefix, then profile-use build
g++ -O3 -std=c++17 -fprofile-generate=<pgo-dir> ... -o npc_pgogen
./npc_pgogen <image> 200000
# copy <binary>-model.gcda / -npc_main.gcda to the profile-use binary name
g++ -O3 -std=c++17 -fprofile-use=<pgo-dir> -fprofile-correction ... -o npc_pgo
```

## 7. Reproduce the primary result

Run from the mainline integration tree `/home/abc/gsim-sv-proto` (branch
`master`; Stage 2 code freeze `129fcea`, docs/status commits on top).

```sh
cd /home/abc/gsim-sv-proto

# EIR from the frozen Stage 1 N1 IR
python3 -m gen.eir.build \
    --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
    --out /home/abc/gsim-sv-proto/out/eir/npc.eir.json --policy cost

# grouping: 518 groups, cap 35 nodes / cap 320 ops
python3 -m gen.eir.group --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
    --out /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json \
    --cap 35 --cap-ops 320

# fused codegen (compact dirty commit; CSE off, chunk 4 by default)
python3 -m gen.eir.codegen --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
    --groups /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json --cap 320 \
    --out /home/abc/gsim-sv-proto/out/stage2/final/model_plain --dirty-regs

g++ -O3 -std=c++17 -I /home/abc/gsim-sv-proto/out/stage2/final/model_plain \
    /home/abc/gsim-sv-proto/out/stage2/final/model_plain/model.cpp \
    /home/abc/gsim-sv-proto/bench/npc_main.cpp \
    -o /home/abc/gsim-sv-proto/out/stage2/final/npc_plain2

# one-command prefix + full + 3-round A/B (E4 harness)
python3 /home/abc/gsim-sv-proto/bench/stage2.py --workspace /home/abc/gsim-sv-proto \
    --eir /home/abc/gsim-sv-proto/out/eir/npc.eir.json \
    --groups /home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json --cap 320 \
    --codegen-arg=--dirty-regs --mode both --prefix-cycles 200000 \
    --rounds 3 --out /home/abc/gsim-sv-proto/bench/results/stage2/final-stage2
```

Artifacts on mainline `/home/abc/gsim-sv-proto`:

- EIR: `/home/abc/gsim-sv-proto/out/eir/npc.eir.json` (sha `6da3283d...`),
  groups `/home/abc/gsim-sv-proto/out/eir/npc.groups.g320.json` (sha
  `c152102b...`).
- Model/binary: `/home/abc/gsim-sv-proto/out/stage2/final/model_plain/`,
  `/home/abc/gsim-sv-proto/out/stage2/final/npc_plain2` (sha `9f762bba...`).
- Primary A/B: `/home/abc/gsim-sv-proto/bench/results/stage2/final-stage2/`
  (PASS, 2.15x; raw rounds in `full/ab/round-*`).
- PGO A/B: `/home/abc/gsim-sv-proto/bench/results/stage2/final-ab/`
  (PASS, 2.96x; raw rounds in `round-*`).
- Plain manual A/B: `/home/abc/gsim-sv-proto/bench/results/stage2/final-ab-plain/`
  (raw rounds in `round-*`).

## 8. Branches / worktrees

| branch | worktree | HEAD | state |
|---|---|---|---|
| `master` (mainline) | `/home/abc/gsim-sv-proto` | `129fcea` + docs | frozen Stage 2 integration |
| `s2-lead` | `/home/abc/gsim-sv-proto-s2lead` | `129fcea` | E1+E2+E3+E4 merged, report/logs |
| `e1-eir` | `/home/abc/gsim-sv-proto-s2e1` | `f919d66` | EIR schema/builder/flatten/census, equivalence |
| `e2-codegen` | `/home/abc/gsim-sv-proto-s2e2` | `f6b9511` | fused codegen, compact dirty, fixtures |
| `e3-opt` | `/home/abc/gsim-sv-proto-s2e3` | `fef3b79` | grouping + opt, official groups |
| `e4-bench` | `/home/abc/gsim-sv-proto-s2e4` | `4de4360` | Stage 2 harness, prefix/A/B |

Stage 1 branches/worktrees are untouched.

## 9. Caveats

- A is the profile's static primitive-op count per active group. Actual
  executed ops are lower because GCC branches/CSEs; the wall/A proxy is an
  upper bound on per-op cost, not an instruction count.
- `C` is reported two ways: E3's unique producer-consumer group cut (23,092)
  and E2's per-leaf insertion count (36,144). Gate 1 uses the former.
- The PGO result is workload-specific (trained on the first 200k cycles of the
  same image). The plain `-O3` 2.15x result does not depend on PGO.
- The EIR is a derived layer; the v1 IR remains the extractor output and the
  reference semantics. `gen/eir/flatten.py` lowers EIR back to v1 for
  differential testing.
