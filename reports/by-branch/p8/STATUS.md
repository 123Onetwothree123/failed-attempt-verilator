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

PGO is workload-specific (profile = first 200k cycles of a NPC workload),
same training regime as the frozen GCC PGO reference. Cross-image training
(A microbench, B variant, C CoreMark 5) gives 32.7-36.9% over same-image
plain, so it is workload-family specific, not checkpoint-specific.
`-march=x86-64-v3` is an ISA baseline (AVX2/BMI2/FMA; Intel Haswell 2013+,
AMD Excavator 2015+), not `-march=native`; it is 0.7-2.6% faster than
generic x86-64 and 1.4-2.2% faster than v2. `x86-64-v2` is the safe fallback
(30.8-33.9% PGO gain). `-march=v4` SIGILLs on this AVX-512-less Arrow Lake
CPU; `-march=native` is 0.6-0.7% slower than v3. BOLT skipped: no `perf`,
`llvm-bolt` or `perf2bolt` anywhere on the host.

Correctness on finalists: full UART `0a299bbf...` (1,510,403 cycles, good
trap), 200k prefix `1d40202d...`, second image `9a43e64a...`, CoreMark 5
`ee94ccc0...`; every cross-image cell PASS. RSS 135.9-136.3 MB; `.text`
1,004,785 B plain-LTO / 1,433,321 B PGO+v3.

Plain LTO: A 3.7841, B 4.2979, C 14.7409 s (1.026x / 1.015x / 1.013x over
frozen plain). PGO+v3: A 2.8886, B 3.2617, C 10.7821 s in the cross matrix
(0.99x GSIM on A/C, 0.96x on B).

## Item ledger

| item | result | action |
|---|---|---|
| P8-A compiler | plain `-flto` +1.77%; clang PGO +31% (not the P6 +0.24%); PGO+v3 +1.65% over PGO; GCC march -2%; PGO+LTO -5% | **KEEP** build flags |
| P8-A cross-image PGO | 3x3 A/B/C matrix, 32.7-36.9% vs same-image plain; diagonal 33.4-35.5%; min 32.7% >= 20%; 2.5-4.4% faster than GCC PGO | **release alternative** |
| P8-A ISA | v3 +0.65/+1.64/+2.61% over generic, +1.41/+2.20/+1.76% over v2 on A/B/C; v2 ~= generic; v4 SIGILL; native slower | **v3; v2 fallback** |
| P8-B act-batch | k=4 +1.11% isolated (5 rounds), but +0.21% under LTO, -1.67% under PGO+v3 | not shipped; patch kept |
| P8-C always-active | 8 groups at 99.75% full-image rate, bodies 7.4-13.1 KB; unconditional execution -0.63% | reverted |
| P8-D field compression | all-narrow -20.4%, cold -0.15%, narrow+fanout1 -11.5%; class-0 storage only 41 KB / 136 MB | reverted |

## Artifacts

- `P8-PROGRAM.md`, `P8-REPORT.md` (full tables and reasoning).
- `bench/p8_build_a.sh` (reproducible compiler matrix; flock + cores 13,14).
- `bench/p8_xpgo.sh` (train A/B/C profiles, build v3 binaries);
  `bench/p8_xmatrix.py` (matrix table).
- `bench/p8_ab.py` (interleaved full-image A/B, core 13, `wall/user < 1.15`).
- `bench/p8_c_analyze.py`, `bench/p8_b_census.py`, `bench/p8_d_census.py`,
  `bench/p8_act_census.py` (read-only statistics).
- `bench/p8-codegen-experiments.patch` (B/C/D prototypes, default-off; not
  applied to the branch).
- `bench/results/p8/` raw A/B JSON + UARTs; generated models and binaries
  under `out/p8/` (not committed).

## Next

Ship one of two builds: (1) plain `-flto`, no profile, maximum portability;
(2) clang PGO + `-march=x86-64-v3` with a 200k workload prefix, the same
tier as GCC PGO and 2.5-4.4% faster than it, with `-march=x86-64-v2` as the
no-AVX2 fallback. The model itself is frozen; no further single-thread code
lever survived measurement.
