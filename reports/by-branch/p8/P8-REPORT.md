# P8 report: compiler ceiling, activation batching, always-active, field compression

Date: 2026-12-06. Owner: P8 lead. Base: frozen P7 master `e06d445`
(`model.cpp` sha `da14bec0...`, 795 groups, 5,201 fields, 100 active words).
Worktree `/home/abc/gsim-sv-proto-p8`, branch `p8`.
Status: **gate passed on both groups by P8-A.** No product source change is
kept; the win is the build configuration. B/C/D are measured negative or
redundant and are reverted (B patch retained).

Headline (full NPC, 1,510,403 cycles, UART `0a299bbf...`, 5 interleaved
rounds on core 13, every `wall/user <= 1.001`):

| build | wall s | vs frozen | vs Verilator-GCC 12.602 | vs GSIM 2.870 |
|---|---:|---:|---:|---:|
| frozen plain clang 23 `-O3` | 3.8809 | 1.000x | 3.247x | 0.740x |
| **plain clang `-O3 -flto`** | **3.7841** | **1.0256x** | 3.330x | 0.758x |
| frozen GCC PGO | 2.9688 | 1.000x | 4.245x | 0.967x |
| **clang PGO + `-march=x86-64-v3`** | **2.8703** | **1.0344x** | **4.390x** | **1.000x** |
| clang PGO (generic) | 2.9178 | 1.0175x | 4.319x | 0.984x |

The frozen baseline is now matched by a clang PGO build that is 31% faster
than plain clang. The P8 gate is met twice: plain 3.7841 s <= 3.80 s
(+2.56%) and PGO 2.8703 s <= 2.91 s (+3.44% over GCC PGO 2.9688). Note the
PGO numbers are workload-specific (profile = first 200k cycles of the same
image), exactly like the frozen GCC PGO reference.

Cross-image validation (§1b): a profile from *any* of the three images
(microbench A, variant B, CoreMark 5 C) gives 32.7-36.9% over the
same-image plain clang, so the profile is workload-family specific, not
checkpoint-specific. On CoreMark 5 the PGO+v3 build is 10.78 s vs 14.76 s
plain (4.49x Verilator-GCC, 0.99x GSIM); on the variant image it is 3.26 s
vs 4.40 s. The ISA study (§1c) shows x86-64-v3 buys 0.7-2.6% over generic
x86-64 and 1.4-2.2% over v2; v2 is the safe fallback.

## 1. P8-A compiler ceiling — KEEP

Model source is unchanged (`da14bec0...`) for every entry. Compilers: clang
23.1.5, GCC 16.2.1. `-march=native` / `v3` / `v4` are host-specific
(Intel Core Ultra 9 275HX; `v4` requires AVX-512 and SIGILLs on this host,
so all `v4` runs are empty/dropped). BOLT is skipped: there is no `perf`,
`llvm-bolt` or `perf2bolt` anywhere on the host, and the P7 report already
documents that `perf_event_open` is denied.

### Plain group (no profile), 5 rounds

| variant | wall s | speedup vs frozen | `.text` B | compile s | max RSS KiB |
|---|---:|---:|---:|---:|---:|
| clang `-O3` (frozen) | 3.8809 | 1.0000 | 1,017,687 | 13.8 | 135,992 |
| **clang `-O3 -flto`** | **3.7841** | **1.0256** | **1,004,785** | **17.9** | **135,948** |
| clang `-O3 -march=v3` | 3.8221 | 1.0154 | 1,012,359 | 13.1 | — |
| clang `-O3 -flto -march=v3` | 3.7803 | 1.0266 | 1,001,015 | 17.2 | — |
| gcc `-O3` | 4.1408 | 0.9373 | 1,421,000 | 49.1 | 136,392 |
| gcc `-O3 -march=native` | 4.2221 | 0.9192 | 1,421,864 | 47.9 | — |
| gcc `-O3 -march=v3` | 4.1944 | 0.9253 | 1,424,040 | 48.7 | — |
| gcc `-O3 -march=v4` | SIGILL | — | — | 48.9 | — |

`-flto` is +1.77% (3.8534 -> 3.7841 in the 5-round confirmation, every round
1.014-1.021) and +1.46% on the second image. `-march=v3` adds nothing once
LTO is on (1.0017x). GCC loses 1.8-2.0% with every usable `-march`; v4 does
not run on this CPU. Plain choice: **clang `-O3 -flto`**.

### PGO group, 5 rounds (profile = 200k prefix, same image)

| variant | wall s | vs frozen GCC PGO | `.text` B | compile s (+instrument/train) |
|---|---:|---:|---:|---:|
| GCC PGO (frozen) | 2.9688 | 1.0000 | 1,451,865 | 52.4 (+95.8) |
| GCC PGO `-march=v3` | 3.0556 | 0.9716 | 1,511,721 | 47.9 |
| GCC PGO `-march=native` | 3.0679 | 0.9678 | 1,509,609 | 47.6 |
| GCC PGO `-flto` | 2.9921 | 0.9922 | 1,441,280 | 44.5 |
| clang PGO (generic) | 2.9178 | 1.0175 | 1,440,006 | 19.0 (+26.6) |
| **clang PGO `-march=v3`** | **2.8703** | **1.0344** | **1,433,321** | **18.9 (+26.6)** |
| clang PGO `-march=native` | 2.8830 | 1.0298 | 1,423,561 | 19.3 |
| clang PGO `-flto` | 3.0082 | 0.9869 | 1,165,578 | 33.3 |
| clang PGO `-flto=thin` | 3.0311 | 0.9795 | 1,167,304 | 31.9 |
| clang PGO `-march=v3 -mtune=native` | 2.8710 | 0.9978 vs v3 | 1,423,417 | 19.1 |
| clang PGO `-march=v3 -fno-exceptions -fno-rtti` | 2.8793 | 0.9978 vs v3 | 1,432,933 | 18.8 |
| clang `-O2` PGO `-march=v3` | 2.8802 | 0.9973 vs v3 | 1,421,769 | 18.7 |

PGO + LTO is 4.4-5.6% slower than PGO alone in both compilers; LTO and PGO
overlap and LTO changes the hot layout for the worse. `-march=v3` is worth
+1.65% over generic clang PGO on the primary image and +2.55% on the second
image (3.3213 -> 3.2377 s). GCC PGO + `-march` loses 3%. PGO choice:
**clang `-O3 -march=x86-64-v3` + 200k profile**.

The direct 5-round A/B against the GCC PGO binary built today is
2.9561 -> 2.8702 s (**1.0316x**), and against the frozen 2.9688 s it is
1.0344x; both clear the 2.91 s bar.

The P6 note that "clang PGO only gave +0.24%" is **not reproduced**: with
this 200k profile clang PGO gives 1.3199x over clang plain (3.8643 -> 2.9324
in the first screen, 3.8534 -> 2.9178/2.8703 in confirmations). The PGO
profile is real (`.text` grows 1.018 MB -> 1.433 MB from profile-driven
inlining, and the same shortcut lifts the second image).

Correctness: every timed binary passed the full UART golden and the 200k
prefix golden (`1d40202d...`); `p8_ab.py` discards any round with a bad UART
or `wall/user >= 1.15`.

## 1b. P8-A cross-image PGO generalization — not checkpoint-specific

Protocol: one clang PGO+v3 binary per training image (A = microbench, B =
variant 4x, C = CoreMark 5), each trained on the first 200,000 cycles of that
image with the same generic instrumented binary, then all three tested on
every image in one interleaved trial against plain clang `-O3` (same trial,
core 13). A/B used 3 rounds, C 2 rounds (each C round is ~50 s). All cells
pass the image's full UART golden and `HIT GOOD TRAP`; `wall/user <= 1.003`.

Wall medians in seconds; gain is against the same-image plain clang `-O3`
reference measured in that trial (`A 3.8784`, `B 4.3959`, `C 14.7565`):

| train \ test | A | B | C |
|---|---:|---:|---:|
| A (microbench) | 2.8886 (34.3%) | 3.2617 (34.8%) | **10.7821 (36.9%)** |
| B (variant 4x) | 2.8997 (33.8%) | 3.2952 (33.4%) | 10.8748 (35.7%) |
| C (CoreMark 5) | 2.9165 (33.0%) | **3.3118 (32.7%)** | 10.8936 (35.5%) |

Same-image diagonal is 33.4-35.5%; cross-image is 32.7-36.9%, and the
minimum cell (C-trained on B) is **32.7%**, far above the 20% release bar.
The diagonal is not better than the off-diagonal: training on a different
image costs at most 1.6 points and on average about 0.4. The profile is
therefore a property of this NPC workload family, not of one checkpoint's
first 200k cycles. This reproduces P5's GCC PGO cross-training finding
(minimum 26.74%) with a stronger compiler: clang PGO is 2.5-4.4% faster
than the P5 GCC PGO medians on all three images
(2.9688/3.4051/11.0642 -> 2.8886/3.2617/10.7821). Direct interleaved A/B
in this session (both binaries trained on A) confirms it: A 2.9561 ->
2.8702 (3.2%), B 3.3686 -> 3.2528 (3.5%); C against the P5 median
11.0642 -> 10.7821 (2.6%).

Absolute context: A/B/C at 2.89/3.26/10.78 s are 4.36x/4.28x/4.49x the
Verilator-GCC references (12.602/13.945/48.419 s) and 0.6%/3.7%/0.8% from
GSIM (2.870/3.144/10.701 s). The earlier 2.8703 s A median and this
2.8886 s cell differ by 0.6%, inside the ~2% run-to-run wall noise of this
host; relative gains are measured within a trial.

## 1c. P8-A ISA portability: v2 vs v3 (not native)

Same trained profile (A), same model, only `-march` changes. Plain reference
is the same-trial `-O3` clang; 3 rounds (C: 2). All cells correct.

| test | plain s | generic x86-64 | x86-64-v2 | x86-64-v3 |
|---|---:|---:|---:|---:|
| A | 3.8914 | 2.9530 (31.8%) | 2.9752 (30.8%) | **2.9338 (32.6%)** |
| B | 4.4464 | 3.3598 (32.3%) | 3.3783 (31.6%) | **3.3055 (34.5%)** |
| C | 14.8805 | 11.2084 (32.8%) | 11.1161 (33.9%) | **10.9236 (36.2%)** |

v3 is best on all three images: +0.65%/+1.64%/+2.61% over generic x86-64
and +1.41%/+2.20%/+1.76% over v2. v2 is statistically indistinguishable
from generic (-0.75%, -0.55%, +0.83%), so the extra gain comes from the
AVX2/BMI2/FMA tier, not from SSE4.2/POPCNT.

Portability statement, not "native":

- `x86-64-v3` = AVX, AVX2, BMI1/2, FMA, MOVBE. Supported by Intel Haswell
  (2013) and later, AMD Excavator (2015) / Zen and later: the practical
  floor is most x86 machines from 2015 on. It is **not** universal (older
  CPUs, some Atom/low-power parts) and is not `-march=native`.
- `x86-64-v2` = SSE4.2/POPCNT/CMPXCHG16B (Nehalem 2008+) is the safe
  fallback; it keeps 30.8-33.9% of the PGO gain and loses only 1.4-2.2%
  against v3.
- `x86-64-v4` (AVX-512) is unusable on this host (Arrow Lake consumer has
  no AVX-512; the binary SIGILLs), so it is not a release option.
- `-march=native` measured 0.6-0.7% slower than v3 here; do not ship it.

## 2. P8-B batched activation propagation — isolated KEEP, not shipped

Implementation (measurement patch `bench/p8-codegen-experiments.patch`,
default-off flag `--act-batch --act-batch-min N`): for each group, count the
field->target-word edges of that group; for every target word with `k >= N`
edges, declare one `uint8_t _awW = 0`, replace the `k` memory RMWs
`active_[W] |= mask & (0-_t)` with register ORs into `_awW`, and flush once
with `active_[W] |= _awW` at group end. Words with `k < N` keep the direct
form (batching a single edge is a net loss). Ordering is preserved: the flush
happens before the next group's bit test, and activations to the group's own
word still go through `f` exactly as before.

Static census (model.cpp): 9,189 field->group edges; 1,022 of 2,053 target
words have `k >= 3`. The `k >= 3` form turns 23,841 static activation ops
into 14,959 (-37.4%) and shrinks `.text` by 10,288 B.

| variant | A/B | speedup | `.text` B | verdict |
|---|---|---:|---:|---|
| k=2 | 3 rounds vs plain | 1.0076 | 1,008,279 | below 1% |
| k=3 | 3 rounds vs plain | 1.0135 | 1,007,399 | noisy screen |
| **k=4** | **5 rounds vs plain** | **1.0112** | **1,007,399** | **isolated KEEP** |
| k=5 | 3 rounds vs plain | 1.0045 | 1,010,215 | below 1% |
| k=6 | 3 rounds vs plain | 1.0086 | 1,012,583 | below 1% |
| k=8 | 3 rounds vs plain | 1.0001 | 1,013,191 | no gain |

k=4 wins (every one of the 5 rounds 1.008-1.020); image 2 gives 1.0134.
But the release configurations absorb it:

| context | speedup of k=4 |
|---|---:|
| clang plain (base -> b4) | 1.0112 |
| clang `-flto` (lto -> lto+b4) | **1.0021** (5 rounds) |
| clang PGO (pgo -> pgo+b4) | 1.0010 |
| clang PGO+v3 (pgo_v3 -> pgo_v3+b4) | **0.9833** |

So B is a real +1.1% on the bare `-O3` build but redundant under LTO
(+0.2%) and negative under the best PGO build (-1.7%). Since the shipped
builds are LTO plain and PGO+v3, **B is not enabled in the product**; the
patch and raw results are kept for reproduction. Model source stays
`da14bec0...`.

## 3. P8-C always-active group fast path — no-go

200k-prefix pass profile (203,827 steps, 795 groups, 123.11 group executions
per step):

| activation rate | groups | exec share |
|---|---:|---:|
| < 0.01 | 145 (18.2%) | 0.03% |
| 0.01-0.10 | 351 (44.2%) | 19.53% |
| 0.10-0.50 | 240 (30.2%) | 45.90% |
| 0.50-0.90 | 51 (6.4%) | 28.16% |
| 0.90-0.99 | 8 (1.0%) | 6.38% |
| >= 0.99 | **0** | 0% |

The "0 groups >= 99%" line is an artifact of the 200k prefix: those 8
groups run in every one of the 200,000 measurement steps and are inactive
only during the 3,827 image-load/reset steps, so over the full image their
rate is 1,510,403/1,514,230 = **99.75%**. They are gids
`6,31,62,130,144,674,772,776`, 1.0% of groups and 6.38% of executions, and
their bodies are **7.4-13.1 KB of source / 16-97 statements** each. No
qualifying group is below 1.6 KB.

Implementing the fast path (execute the body without the `f & bit` test,
still inside the word-liveness check; groups with side-effect sinks are
excluded, and the recomputation is idempotent because an inactive group's
inputs are unchanged, so `_t=0` and no activation is produced) gives:

| variant | 5-round speedup | `.text` B |
|---|---:|---:|
| 8 unconditional groups | **0.9937** | 1,018,327 |

It is correct but 0.63% slower: eight removed bit tests cannot pay for the
disturbed hot layout. **Reverted.**

## 4. P8-D selective field compression — no-go

Class-0 field census (profile write rate = rate of the owning group; a field
is written once per group execution):

| set | fields | save if narrowed | writes/step |
|---|---:|---:|---:|
| all class-0 (8 B each, 41,304 B) | 5,163 | 34,113 B | 767.6 |
| cold, rate < 0.01 | 917 | 5,812 B | 0.20 |
| narrow <= 32 bit, fanout = 1 | 2,748 | 19,099 B | 304.6 |
| cold OR (narrow and fanout 1) | 3,362 | 22,879 B | 304.6 |

Widths: 4,795 fields are <= 8 bit, 38 are <= 16, 80 are <= 32, 250 are
33-64. The entire class-0 storage is 41 KB against a 136 MB RSS, so the
best possible footprint saving is 0.025%; the only possible benefit is L1
density for the hot narrow fields.

Prototype (patch kept): `fv8_`/`fv16_`/`fv32_` arrays, explicit
`(uint64_t)` widening on read and truncating store on write, with
`--compress-narrow` (all <= 32 bit) or `--compress-fields FILE` (a nid
list).

| variant | 3-round speedup | `.text` B | field storage |
|---|---:|---:|---:|
| all narrow (4,913 fields) | **0.7962** | 1,105,639 | 7,191 B |
| cold < 0.01 (917 fields) | 0.9985 | 1,022,631 | 35,492 B |
| narrow + fanout 1 (2,748 fields) | **0.8848** | 1,072,871 | 22,205 B |

Compressing narrow hot fields costs 10-20% from the extra widen/narrow
instructions and 55-88 KB of `.text`; compressing only cold fields is
neutral (-0.15%) and cannot matter at 5.8 KB. **Reverted.**

## 5. Lever ledger

| lever | measured effect | status |
|---|---|---|
| **P8-A plain clang `-flto`** | **1.0256x vs frozen (3.8809 -> 3.7841), image2 1.0146x** | **KEEP (build)** |
| **P8-A clang PGO + `-march=v3`** | **1.0344x vs GCC PGO (2.9688 -> 2.8703), image2 +2.55% vs PGO** | **KEEP (build, workload-trained)** |
| **P8-A cross-image PGO** | **32.7-36.9% vs same-image plain on A/B/C; diagonal 33.4-35.5%; 2.5-4.4% faster than GCC PGO** | **release alternative** |
| **P8-A ISA v2/v3** | **v3 +0.7-2.6% over generic, +1.4-2.2% over v2; v2 ~= generic; v4 SIGILL; native slower** | **v3, v2 fallback** |
| GCC `-march` native/v3 | 0.98x | no-go |
| GCC PGO + `-march` / `-flto` | 0.97x / 0.98x | no-go |
| clang PGO + LTO / thin-LTO | 0.9869 / 0.9795 | no-go |
| BOLT | no `perf`/`llvm-bolt`/`perf2bolt` on host | skipped |
| P8-B act-batch k=4 | 1.0112 isolated; 1.0021 under LTO; 0.9833 under PGO+v3 | not shipped |
| P8-C 8 unconditional groups | 0.9937 | reverted |
| P8-D all-narrow / cold / narrow-fanout1 | 0.7962 / 0.9985 / 0.8848 | reverted |

## 6. Final gate and release recommendation

Gate (full NPC A, 1,510,403 cycles, UART `0a299bbf...`):

| group | shipped build | wall s | bar | result |
|---|---|---:|---:|---|
| plain | clang `-O3 -std=c++17 -flto` | **3.7841** | <= 3.80 | PASS (+2.56%) |
| PGO | clang PGO + `-march=x86-64-v3` | **2.8703** | <= 2.91 | PASS (+3.44%) |

Cross-image (3 images, 3x3): every cell 32.7-36.9% over same-image plain
clang, minimum 32.7% >= 20%, so clang PGO+v3 is marked as a **release
alternative on the same tier as GCC PGO**, not checkpoint-specific. It is
still labelled "weak workload-specific" exactly like GCC PGO: the profile
is trained on a workload prefix and must be retrained if the workload family
changes.

### Recommended config 1: plain (default, no profile)

```sh
clang++ -O3 -std=c++17 -flto -I MODEL MODEL/model.cpp bench/npc_main.cpp -o npc
```

3.7841 / 4.2979 / 14.7409 s on A/B/C (1.026x / 1.015x / 1.013x over the
frozen plain clang); `.text` 1,004,785 B, RSS 135.9 MB, compile 17.9 s.
No workload input, no ISA assumption beyond baseline x86-64.

### Recommended config 2: clang PGO + x86-64-v3 (release alternative)

```sh
clang++ -O3 -std=c++17 -fprofile-instr-generate=$P.profraw \
    -I MODEL MODEL/model.cpp bench/npc_main.cpp -o pgogen
taskset -c 13 ./pgogen TRAIN_IMAGE 200000        # representative prefix
llvm-profdata merge -o $P.profdata $P.profraw
clang++ -O3 -std=c++17 -march=x86-64-v3 -fprofile-instr-use=$P.profdata \
    -I MODEL MODEL/model.cpp bench/npc_main.cpp -o npc
```

A/B/C at 2.889/3.262/10.782 s (same-image training; 32.7-36.9% over plain,
2.5-4.4% faster than GCC PGO); `.text` 1,433,321 B, RSS 136.3 MB. Any of
A/B/C works as the training image. Requires AVX2/BMI2/FMA (Intel Haswell
2013+, AMD Excavator 2015+/Zen): most 2015+ x86. If that floor is too high,
use `-march=x86-64-v2` or omit `-march`: the PGO gain stays 30.8-33.9%,
only 1.4-2.2% behind v3. Do not ship `-march=native` (0.6-0.7% slower here)
or `v4` (SIGILL on AVX-512-less CPUs).

Correctness: full UART on all three images, 200k prefixes, and every matrix
cell PASS; product model source remains the frozen P7 `da14bec0...`; all
four experimental codegen changes are reverted except the retained patch.

## 7. Reproduce

```sh
bench/p8_build_a.sh        # all P8-A variants under build.lock, cores 13,14
python3 bench/p8_ab.py --baseline out/p8/a/bin/clang \
  --candidate out/p8/a/bin/clang_lto --rounds 5 --out bench/results/p8/ab-lto
python3 bench/p8_ab.py --baseline out/p8/a/bin/gcc_pgo \
  --candidate out/p8/a/bin/clang_pgo_v3 --rounds 5 \
  --out bench/results/p8/ab-pgo

# cross-image PGO matrix: train A/B/C, build one v3 binary per profile
bench/p8_xpgo.sh
python3 bench/p8_xmatrix.py          # reads bench/results/p8/x-{A,B,C}/ab.json

# B/C/D experiments: apply bench/p8-codegen-experiments.patch, then
# --act-batch --act-batch-min 4 / --always-active 6,31,... / --compress-fields.
python3 bench/p8_c_analyze.py out/p8/pp/pfx.err out/p8/base/model.cpp
PYTHONPATH=. python3 bench/p8_d_census.py out/p8/pp/pfx.err
```

Raw A/B JSON and UARTs: `bench/results/p8/` (matrix `x-*`, ISA `y-*`,
plain/PGO confirmations `a-*`, B `b-*`, C `c-*`, D `d-*`). Pass profile:
`out/p8/pp/pfx.err` (not committed). Experiment patch:
`bench/p8-codegen-experiments.patch`.

### Measurement limitation

No usable PMU on this host (`perf` absent, `perf_event_open` denied), so the
report uses isolated interleaved wall with `wall/user` validation,
`.text`, max RSS, compile time and exact dynamic counts from
`--pass-profile` instead of branch/cache counters.
