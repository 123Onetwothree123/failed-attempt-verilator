# P8 status

Date: 2026-12-06. Branch `p8`, worktree `/home/abc/gsim-sv-proto-p8`,
base `e06d445` (= P7 frozen `2fa3411` + MT docs).

## State: complete; gate passed by P8-A

Frozen model source `da14bec0...` is unchanged. The two shipped builds are
compiler configurations:

| build | wall s | vs frozen | gate |
|---|---:|---:|---|
| plain `clang++ -O3 -std=c++17 -flto` | **3.7841** | 1.0256x vs 3.8809 | <= 3.80 PASS |
| `clang++ -O3 -std=c++17 -march=x86-64-v3 -fprofile-instr-use=<200k>` | **2.8703** | 1.0344x vs 2.9688 | <= 2.91 PASS |

PGO is workload-specific (profile = first 200k cycles of the primary NPC
image), same training regime as the frozen GCC PGO reference. `-march=v3`
is host-specific (x86-64-v3); `-march=v4` SIGILLs on this AVX-512-less
Arrow Lake CPU. `-march=native` is worse than v3. BOLT skipped: no `perf`,
`llvm-bolt` or `perf2bolt` anywhere on the host.

Correctness on finalists: full UART `0a299bbf...` (1,510,403 cycles, good
trap), 200k prefix `1d40202d...`, second image `9a43e64a...`; RSS
135.9-136.3 MB; `.text` 1,004,785 B plain-LTO / 1,433,321 B PGO+v3.

## Item ledger

| item | result | action |
|---|---|---|
| P8-A compiler | plain `-flto` +1.77%; clang PGO +31% (not the P6 +0.24%); PGO+v3 +1.65% over PGO; GCC march -2%; PGO+LTO -5% | **KEEP** build flags |
| P8-B act-batch | k=4 +1.11% isolated (5 rounds), but +0.21% under LTO, -1.67% under PGO+v3 | not shipped; patch kept |
| P8-C always-active | 8 groups at 99.75% full-image rate, bodies 7.4-13.1 KB; unconditional execution -0.63% | reverted |
| P8-D field compression | all-narrow -20.4%, cold -0.15%, narrow+fanout1 -11.5%; class-0 storage only 41 KB / 136 MB | reverted |

## Artifacts

- `P8-PROGRAM.md`, `P8-REPORT.md` (full tables and reasoning).
- `bench/p8_build_a.sh` (reproducible compiler matrix; flock + cores 13,14).
- `bench/p8_ab.py` (interleaved full-image A/B, core 13, `wall/user < 1.15`).
- `bench/p8_c_analyze.py`, `bench/p8_b_census.py`, `bench/p8_d_census.py`,
  `bench/p8_act_census.py` (read-only statistics).
- `bench/p8-codegen-experiments.patch` (B/C/D prototypes, default-off; not
  applied to the branch).
- `bench/results/p8/` raw A/B JSON + UARTs; generated models and binaries
  under `out/p8/` (not committed).

## Next

Nothing to pursue on the single-thread line: the model is frozen and the
remaining 2.6% / 3.4% is compiler selection. If a future workload changes the
PGO training set, retrain; otherwise ship `-flto` plain and the v3 PGO build.

---

# P13 status: front-end distortion census

Date: 2026-12-06. Branch `p13`, worktree `/home/abc/gsim-sv-proto-p13`.
Read-only measurement; no product code or default codegen changed.
Full report: `FE-CENSUS.md`.

## State: complete

GSIM **can** dump its graph. `--dump --dump-json --dump-assign-tree
--dump-stages=TopoSort` gives 144,178 nodes / 183,568 edges with ops, widths
and signs. `TopoSort` is the first complete stage; the `Init` dump only has
source supernodes (1,142 reg sources, inputs, outputs) and undercounts ops by
~3 orders of magnitude. `Final` is used for resolved widths and post-opt
counts.

| Stage | Primitive data ops |
|---|---:|
| GSIM TopoSort (raw FIRRTL) | 92,268 |
| Verilator AST (pre-extract) | 102,554 (+11.1%) |
| v1 raw extract | 157,482 (+70.7%) |
| v1 pruned (EIR input) | 92,418 (+0.2%) |
| EIR inline instances | 126,536 (+36.9% vs pruned) |
| GSIM Final (post-opt) | 43,715 (-52.6% vs TopoSort) |

- Composition (pruned v1 / FIRRTL): `eq` 2.21x, `mux+when` 1.39x,
  `extend` 24.2x, `slice` 0.39x, `add` 0.94x. Total size converges; the mix
  does not.
- Case decode: 64.1% of pruned v1 muxes select on `eq(x, const)`; 97.8% of
  `eq` ops compare against constants.
- EIR duplication: 34,118 extra inline instances, 81.3% are `mux`+`eq`.
- Support: 2.57x names / 1.90x bits vs FIRRTL; v1 has 2.37x more register
  variables (2,707 vs 1,142), 977 of them split vector elements.
- `_GEN_`: 1,405 pruned v1 wire names, 0 structural reads, 0 FIRRTL names.
  A `_GEN_` merge pass has no target.

## Artifacts

- `FE-CENSUS.md` (tables, conclusions, repro commands)
- `bench/p13_fe_census.py`, `bench/p13_attrib.py`, `bench/p13_report.py`
- `bench/results/p13/*.json` (small)
- Raw GSIM dumps (not committed): `/home/abc/p13/gsim_topo/`,
  `/home/abc/p13/gsim_final/`

## Recommendation

Priority: (1) case/one-hot normalization (upper bound -21.9% EIR op traffic;
gating trade-off must be measured), (2) implicit-width / extension folding
(-9.8%, no node change), (3) slice/concat chain merging (small, no gating
change). Do not build a `_GEN_` merge pass.
