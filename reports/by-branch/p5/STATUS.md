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
