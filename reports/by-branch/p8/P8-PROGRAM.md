# P8 program: extract the last single-thread margin, measured only

Date: 2026-12-06. Owner: P8 lead. Base: frozen P7 master `e06d445`
(worktree parent `/home/abc/gsim-sv-proto-p7`, branch `p7` @ `2fa3411`).
Worktree `/home/abc/gsim-sv-proto-p8`, branch `p8`.

Frozen baseline (do not re-litigate): g192 + maskor + `--lazy-pre` +
`--commit-changed`, `model.cpp` sha `da14bec0...`, clang 23 `-O3`
**3.8809 s** full NPC (3.24x Verilator-GCC / 2.56x Verilator-clang /
0.728x GSIM), GCC PGO **2.9688 s** (workload-trained). 795 groups, 5,201
fields, 100 active words, 1,510,403 cycles, UART sha `0a299bbf...`.

**Status 2026-12-06: complete, gate passed.** Plain clang `-O3 -flto` is
3.7841 s (<= 3.80) and clang PGO + `-march=x86-64-v3` is 2.8703 s
(<= 2.91). Cross-image PGO (A/B/C, 3x3) is 32.7-36.9% over same-image
plain, so PGO+v3 is a release alternative, not checkpoint-specific; v2 is
the safe ISA fallback. P8-B was +1.1% isolated but redundant under LTO/PGO;
P8-C and P8-D are negative. Final numbers: `P8-REPORT.md`.

Only four items, each an independent A/B. Keep only if isolated full-image
wall gain >= 1%; revert on any correctness failure or > 1% regression.

## 0. Rules

- Each item gets its own A/B against the frozen baseline binary; no mixing.
- Builds: `-j2`, outside `flock /home/abc/gsim-probe/build.lock`.
- Timed runs: `flock /home/abc/gsim-probe/bench.lock -c 'taskset -c 13 ...'`;
  discard any round with `wall/user >= 1.15`.
- `free -g` below 6 GB stops new builds. Builds/models live under `/home`,
  generated models are deleted after measurement.
- Correctness: 200k prefix UART sha `1d40202d...` and full UART sha
  `0a299bbf...` on every candidate.
- Zero logic comments in product/emitted code; no upstream/PR work.

## 1. P8-A compiler ceiling

Measure four groups on the same frozen `model.cpp`:

1. GCC `-O3` plain, plus `-march=native` (host-specific), `-march=x86-64-v3`,
   `-march=x86-64-v4`.
2. GCC PGO (`-fprofile-generate` / `-fprofile-use`) with the same `-march`
   points (PGO training = first 200k cycles of the same image, so every PGO
   number is workload-specific).
3. clang `-O3` plain vs `-flto` vs clang PGO vs PGO+LTO (re-confirm the P6
   +0.24% PGO result on the P7 model).
4. BOLT only if `llvm-bolt`/`perf2bolt` exists anywhere on the host; the
   frozen P7 report says this host has no usable PMU, so expect skip.

Report plain and PGO tables separately; label every `-march` result
host-specific. Keep only a variant that beats the frozen compiler baseline
by >= 1% on the full image with identical UART.

## 2. P8-B batched activation propagation

Current code emits, per changed field, one `active_[w] |= mask & (0-_t)`
(maskor), ~9,305 static field->target edges, ~1,770 dynamic activation
updates per step (1,602 cross-word + 168 same-word). Candidate forms:

1. Per-group accumulation: collect the changed outputs of a group into one
   `uint8_t` per target word, OR once into `active_` at group end.
2. Batch change tests: 64-bit XOR + mask for several fields at once.
3. Merge masks that target the same word (partly already done inside one
   field's target list; extend across fields of a group).

Semantics must be identical: a bit activated by an earlier group is visible
to a later group within the same settle pass; a batch flush at group end
still precedes the next group's bit test. Target 2-5%; keep at >= 1%.

## 3. P8-C always-active group fast path

Instrument per-group activation rate (executions/steps) at full image size.
Report the fraction of groups (and fraction of executions/ops) with rate
>= 90% and >= 99%.

For groups at >= 99% whose body is below a threshold selected from the
measured op/byte distribution, remove the bit test and execute the body
unconditionally in the word loop. The activity mask still arms every group,
so the word-level check remains; only the per-bit branch disappears. Risk:
larger hot bodies increase icache pressure; measure and revert if the full
image does not gain >= 1%.

## 4. P8-D selective cold-field compression

The previous "compress every field to uint8/16/32" lost 21%. This time only
compress fields that are cold (written < 0.01 times per step) or narrow
(width <= 32) with fanout = 1, preserving all hot-path field widths. Measure
RSS, `.text`, wall. Revert unless wall gain >= 1%.

## 5. Gate and stop rule

- Per item: >= 1% isolated full-image wall.
- Cumulative: plain clang >= 2% (<= 3.80 s) or PGO >= 2% (<= 2.91 s).
- Any correctness failure or > 1% regression: revert immediately.
- Time box 2 days. If all four are negative, record "single-thread front
  reached" and freeze.

## 6. Reporting

Every item reports wall (median/min/max, `wall/user`), `.text`, max RSS,
compile CPU, correctness, keep/revert. Final: gate result, kept/reverted
ledger, commit hashes, and the frozen binaries.
