# P4 build/layout report (Stage 3)

Date: 2026-12-05. Worktree `/home/abc/gsim-sv-proto-p4`, branch `p4-build`.
Base master `793067e`. Model: frozen Stage 2 chunk-4, dirty-regs,
CSE-off g320 model (`out/stage3/base`, from EIR sha `6da3283d...` and groups
sha `c152102b...`).

**Revised scope (lead, `s3-lead` `6b9fece`).** The broad flag sweep was stopped
after the screen: build/layout is a minor lever next to P1/P3. Only three
plain builds are re-tested under isolation: `-O3`, `-fno-plt`, `-flto`.
`-march=native` is not a gate candidate. PGO is an appendix and never a gate
result. Earlier screen rows are retained only as ratios with a contention
caveat. The lead validates the final candidate; this report is the build
appendix and the shared harness.

## 1. Isolated plain re-tests (authoritative)

Protocol: every build and every timed run on `taskset -c 5`, every step under
`flock /home/abc/gsim-probe/build.lock`, `pgrep`-quiet check before each A/B,
3-round interleaved A/B against Verilator and GSIM on the same image, and any
run with `wall/user >= 1.15` is re-run (up to 3 attempts). Only these rows are
used for absolute wall claims.

All three builds passed the 200k prefix (80 B sha `1d40202d...`, exact), the
full-image golden checks (513 B sha `0a299bbf...`, checksum `201d82f4a3363350`,
halt PC `0x80003aa6`, code 0, 1,510,403 cycles, good trap), and the interleaved
Verilator/GSIM checks. Every A/B was uncontended on the first attempt
(`wall/user ≈ 1.01`, `timing_valid = true`, 0 contended runs).

| config | flags | wall median s | min/max s | x Verilator | x GSIM | vs O3 | .text B | RSS KiB | compile CPU s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| O3 | `-O3 -std=c++17` | **6.114** | 6.091/6.140 | **2.137x** | 0.482x | — | 1,410,415 | 136,404 | 59.6 |
| noplt | `-O3 -std=c++17 -fno-plt` | 6.215 | 6.199/6.245 | 2.122x | 0.476x | **-0.68%** | 1,410,559 | 136,468 | 58.4 |
| LTO | `-O3 -std=c++17 -flto` | 6.092 | 6.038/6.096 | 2.144x | 0.482x | **+0.34%** | 1,396,630 | 136,452 | 55.1 |

Interpretation: on an isolated core, `-fno-plt` is 0.68% **slower** than plain
`-O3`; `-flto` is 0.34% faster, inside the 1-2% noise band and far below the 2%
adoption bar. Neither add-on is justified for the gate. The screen's 2.30x for
`-fno-plt` was a contention artifact, not a real win.

Absolute-wall note: the Stage 2 frozen number (5.924 s) was measured on core 2
in a different host state; the isolated O3 median is 6.114 s on core 5. Treat
the 3% difference as a core/host floor shift, not a regression. The build/layout
lever moves <=1% either way, so it cannot close the gap from ~6.1 s to Gate A
(4.5 s); that work belongs to P1/P2/P3.

## 2. Plain-build screen (contended: ratios only, not absolute wall)

The 15-config screen ran while P1/P3 held the shared build lock. Many rows show
`wall ≈ 2 x user`, i.e. the process was descheduled by another worker's job.
Absolute wall for a contended row is invalid. Because each row's A/B
interleaves Verilator and the candidate in the same round, the **ratio to the
interleaved Verilator run** is still a usable screen signal; the `wall/user`
column marks how trustworthy a row is. `*.text` and correctness are unaffected
by contention (all rows passed the 200k prefix and full-image golden checks).
Raw results: `bench/results/stage3/p4/screen-plain/<config>/`.

| config | flags (independent idea) | x Verilator | wall s (contended) | median wall/user | .text B |
|---|---|---:|---:|---:|---:|
| O3 | `-O3` (baseline) | 2.13 | 12.213 | 2.02 | 1,410,415 |
| LTO | `-flto` | 2.14 | 12.118 | 2.02 | 1,396,630 |
| noplt | `-fno-plt` | 2.30 | 12.428 | 2.02 | 1,410,559 |
| native | `-march=native` | 2.32 | 7.176 | 1.16 | 1,409,759 |
| ipapta | `-fipa-pta` | 2.14 | 6.129 | 1.01 | 1,410,415 |
| align32 | `-falign-functions=32` | 2.13 | 6.171 | 1.01 | 1,411,151 |
| inl70 | `--param max-inline-insns-single=70` | 2.12 | 6.150 | 1.01 | 1,410,415 |
| inl400 | `--param max-inline-insns-single=400` | 2.12 | 6.192 | 1.01 | 1,410,415 |
| novec | `-fno-tree-vectorize` | 2.09 | 6.259 | 1.01 | 1,458,111 |
| O2 | `-O2` | 2.08 | 6.215 | 1.01 | 1,469,266 |
| x86v2 | `-march=x86-64-v2` | 2.04 | 13.203 | 2.05 | 1,411,151 |
| align64 | `-falign-functions=64` | 1.99 | 6.643 | 1.01 | 1,412,655 |
| x86v3 | `-march=x86-64-v3` | 1.93 | 13.802 | 2.03 | 1,411,119 |
| noexc | `-fno-exceptions -fno-rtti` | 1.91 | 13.700 | 2.02 | 1,410,079 |
| unroll | `-funroll-loops` | 1.21 | 13.361 | 2.02 | 1,430,479 |

Reading the screen: no plain flag moves the ratio beyond ~2.14x except
`-fno-plt`/`-march=native` (~2.30x); `-funroll-loops`, `-fno-exceptions
-fno-rtti`, and `-march=x86-64-v3` regress. `-falign-functions`,
`-fipa-pta`, and the inline-budget parameters are noise-level. `-march=native`
is excluded from gate consideration regardless of the number because the
binary is host-specific; its row is also mildly contended (`wall/user` 1.16).
The isolated re-test then invalidated the `-fno-plt` screen signal: the
contended 2.30x became **2.122x isolated, 0.68% slower than plain `-O3`**. That
is the concrete reason contended rows are ratios only and never gate evidence.

## 3. PGO appendix (never a gate result)

`bench/build_matrix.py` implements reproducible PGO: build with
`-fprofile-generate=<dir>`, train on the first 200k cycles of the same image,
then rebuild the same output path with `-fprofile-use=<dir>
-fprofile-correction` (GCC matches `.gcda` files by output-binary path, so the
two builds must share it). Profile dirs are per-config under the work root.

PGO was **not re-run in this revised pass** (it is not a gate result). The
prior Stage 2 measurement, with its own contended caveat, is:

| build | wall median s | x Verilator | notes |
|---|---:|---:|---|
| Stage 2 plain `-O3` | 5.924 | 2.15 | frozen gate build |
| Stage 2 PGO, chunk 8 non-dirty | 4.344 | 2.96 | workload-specific profile |
| Stage 2 PGO, dirty/chunk 4 | 4.84 | — | PGO+dirty/chunk4 lost to chunk8 |

The profile is trained on this benchmark; it is not evidence of general
performance and must not be used for the gate. Reproduce with
`bench/configs/p4-pgo-c4.json` / `p4-pgo-c8.json` and the same harness.

## 4. Static layout hints (prepared, not measured in this pass)

`patches/0001-stage3-layout-hints.patch` adds `__builtin_expect` to the
`active_[w]` word test (likely taken) and the `f & bit` group-body test (likely
not taken), so GCC can move rarely-entered group bodies out of the fall-through
path. It is a plain-build candidate only; the branch's `gen/eir/codegen.py` is
unmodified. Per the revised scope it was not built or measured here. Expected
upper bound is a fraction of the PGO gain; the lead may request the A/B later.

## 5. Recommendation for the gate candidate

- **Gate build: portable plain `-O3 -std=c++17`** on the frozen chunk-4 model.
  It is the Stage 2 gate configuration, isolated at **6.114 s median / 2.137x
  Verilator** on core 5. Nothing in the re-tests justifies replacing it.
- **`-fno-plt`: do not adopt.** Isolated 6.215 s, 0.68% slower than `-O3`.
- **`-flto`: do not adopt.** Isolated 6.092 s, 0.34% faster, inside the noise
  band and below the 2% adoption bar; it also adds a linker-plugin dependency.
- **Excluded from the gate:** `-march=native` (host-specific),
  `-march=x86-64-v3` (needs AVX2/BMI2 and regressed in the screen), and PGO
  (workload-specific; appendix only).
- Build/layout alone cannot reach Gate A (4.5 s); the gate candidate's gain
  must come from the P1/P2/P3 work. This build choice is the portable floor the
  lead should validate the merged candidate with.

## 6. Reproduce

```sh
cd /home/abc/gsim-sv-proto-p4

# frozen inputs
sha256sum out/eir/npc.eir.json            # 6da3283d...
sha256sum out/eir/npc.groups.g320.json    # c152102b...
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 --out out/stage3/base \
    --dirty-regs

# isolated three-build re-test (core 5, contention-guarded)
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-isolated.json --rounds 3 --baseline O3 \
    --cpu 5 --out-root bench/results/stage3/p4/isolated

# full plain screen (ratios only under contention)
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-plain.json --rounds 1 --baseline O3 \
    --out-root bench/results/stage3/p4/screen-plain

# PGO appendix (chunk 4; use p4-pgo-c8.json with a chunk-8 model)
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-pgo-c4.json --rounds 3 --baseline pgo-c4 \
    --cpu 5 --out-root bench/results/stage3/p4/pgo-c4
```

## 7. Artifacts

- Shared harness: `bench/build_matrix.py` (docstring has the full usage).
- Configs: `bench/configs/p4-plain.json`, `p4-isolated.json`,
  `p4-pgo-c4.json`, `p4-pgo-c8.json`.
- Isolated results/logs: `bench/results/stage3/p4/isolated/<config>/`.
- Contended screen: `bench/results/stage3/p4/screen-plain/<config>/`.
- Layout-hint patch (not applied): `patches/0001-stage3-layout-hints.patch`.
- Work artifacts (binaries, PGO profiles, not committed): `out/stage3/build_matrix/`.
