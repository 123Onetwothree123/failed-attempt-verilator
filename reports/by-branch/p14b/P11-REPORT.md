# P11 report: BOLT post-link optimization

Date: 2026-12-06. Branch `p11`, worktree `/home/abc/gsim-sv-proto-p11`, base
master `3a1f501` (model source `da14bec0...`). No upstream/PR work.

## Headline

BOLT block layout on the plain `clang -O3 -flto` build is a large, robust win:

| build | wall s (5 rounds) | speedup | `.text` B | max RSS KiB |
|---|---:|---:|---:|---:|
| plain `clang -O3 -flto` | 3.866 | 1.000 | 1,004,785 | 136,012 |
| **plain + BOLT (micro-trained)** | **3.040** | **1.270x** | 622,640 hot + 404,343 cold | 136,048 |

That is 21.4% less wall time (3.866 -> 3.040), clears the plain gate
(<= 3.85 s) by a wide margin, and keeps RSS flat.  BOLT does not stack with
PGO: the PGO+v3 build remains the fastest option at 2.87-3.01 s.
Every measured run had `wall/user = 1.000-1.001`, UART
`0a299bbf...`, and the same 1,510,403 cycles.  RSS is unchanged (+36 KiB).

The win is mostly **basic-block reordering** (`ext-tsp`) of the large
`settle_c*` functions: reordering alone is 1.269x, splitting adds the rest,
function reordering/ICF/alignment are noise.  It transfers to a different
image and to a different workload: variant image 1.26-1.27x, CoreMark5
1.28x, and a profile trained on the variant image still gives 1.26x on
microbench.  Block layout is therefore a product-level build option, not a
microbench-specific trick.

## Tooling

- `llvm-bolt` 23.1.5.  **Instrumentation mode is unusable on this host**: every
  x86-64 input (PIE, non-PIE, static, hello world) fails with
  `JITLink failed: ... unsupported edge kind
  RequestGOTAndTransformToPCRel32GOTLoadRelaxable`.  Installing 23.1.3 and
  23.1.4 from the Arch archive gives the same error; rewriting the few
  relaxable GOT relocations to plain GOTPCREL does not help.  The packaged
  BOLT's JITLink lacks the x86-64 GOT edge.
- `perf` 7.3.7 was installed (`sudo pacman -S perf`).  `perf record` works as
  root, but `cycles:u` resolves to the software `task-clock:u` event and
  branch-stack sampling is unsupported (kernel/VM has no usable PMU/LBR).
  All profiles below are therefore `perf2bolt -ba` basic IP samples.
- Because the binary has one unclaimed `.eh_frame` PC-relative relocation,
  `perf2bolt` needs `--strict=0`; the relocation is not in executable code.
- Profile density matters more than anything else: 15k samples gave 1.04x,
  210k gave 1.19x, 1.26M gave 1.26x, 3.19M gave 1.27x.  The final profile is
  15 full runs at 50 kHz (3.19M samples, ~75 s including perf overhead).
  Training on the prescribed 200k prefix (20 repeats, 511k samples) is 2.6%
  slower than the full-run profile (3.176 vs 3.094 s in a direct A/B), so the
  full-image profile is the recommendation.

## P11-A: BOLT on plain LTO

Input: `clang++ -O3 -std=c++17 -flto -Wl,--emit-relocs` on the unchanged
model (`da14bec0...`); `.text` is byte-identical to the release link
(1,004,785 B).  Final BOLT command:

```sh
llvm-bolt npc.rel -data npc.fdata \
  -reorder-blocks=ext-tsp -reorder-functions=hfsort \
  -split-functions -split-all-cold -o npc.bolt
```

| profile | samples | wall s | vs plain | hot/cold `.text` B |
|---|---:|---:|---:|---:|
| 1 run, default 4 kHz | 15k | 3.687 | 1.037x | 469,862 / 563,962 |
| 1 run, 50 kHz | 210k | 3.278 | 1.187x | 576,306 / 455,782 |
| 6 runs, 50 kHz | 1.26M | 3.075 | 1.256x | 613,727 / 413,823 |
| **15 runs, 50 kHz** | **3.19M** | **3.040** | **1.270x** | **622,640 / 404,343** |
| 20x 200k prefix, 50 kHz | 511k | 3.176 | 0.971x vs 15-run | 604,166 / 425,366 |

Same-session plain baselines vary between 3.81 and 3.99 s depending on machine
state, so the speedup column is computed against the interleaved baseline of
that session, not against one fixed number.

Component screen (2 rounds, then confirmed against the full candidate in 3
rounds): block reorder only 1.269x, split only 1.145x, function reorder only
1.013x, full recipe 1.27x.  cdsplit 1.271x, cdsort 1.254x, `-icf=1` 1.259x,
`-reg-reassign` 1.232x, no function reorder 1.210x; in a direct A/B every
component variant is 0.996-1.002x of the full recipe.  Keep the full recipe.

### Cross-image and cross-workload

`bolt_m` = trained on microbench (15 runs), `bolt_v` = trained on
`bench/data/microbench_variant_test4x.bin` (10 runs, 2.42M samples).  All
UART goldens match.

| test image | baseline s | bolt_m | bolt_v |
|---|---:|---:|---:|
| microbench (1,510,403 cycles) | 3.997 | 1.269x | 1.261x |
| variant 4x (`9a43e64a...`) | 4.371 | 1.266x | 1.259x |
| CoreMark5 (`ee94ccc0...`) | 14.628 | **1.283x** | 1.263x |

Training image barely matters; the layout win is a property of the model's
control-flow shape, not of a particular program's data.

## P11-B: BOLT on PGO+v3

PGO is already the faster build (2.87-3.01 s, `.text` 1,433,305 B).  BOLT was
trained the same way (15 runs, 50 kHz, 2.37M samples) and applied to the PGO
binary:

| build | wall s | vs PGO | `.text` B | RSS |
|---|---:|---:|---:|---:|
| PGO+v3 | 2.992 | 1.000 | 1,433,305 | 136,324 |
| PGO+v3 + BOLT full | 3.303 | 0.890x | 656,374 hot + 455,022 cold | 136,408 |
| PGO+BOLT blocks only | 3.302 | 0.898x | 1,109,049 | -- |
| PGO+BOLT blocks+hfsort | 3.294 | 0.902x | 1,109,049 | -- |
| PGO+BOLT blocks+split | 3.428 | 0.878x | -- | -- |

Every BOLT layout variant regresses PGO by 10-12%; BOLT's profile quality for
the PGO binary is reported as 100% CFG discontinuity (plain: 17%), and the
PGO binary already has a profile-driven hot/cold layout that BOLT's sample
profile does not reproduce.

To rule out the PGO-prefix/BOLT-full-run profile mismatch, a control PGO build
was trained on a full image run (`pgo-full`, `.text` 1,457,097 B).  A 3-round
screen suggested 1.013x, but a 5-round confirmation is only 1.007x
(2.957 vs 2.942 s, below the 1% bar; not kept).  BOLT on that binary, with its
own 2.0M-sample full-run profile, still regresses to 3.279 s (**0.893x**).
The prefix/full-profile mismatch is therefore not the cause of the BOLT
regression.  **Do not stack BOLT on PGO**; keep PGO+v3 as the fastest build.

## P11-C: other post-link levers

| lever | speedup (3 rounds) | verdict |
|---|---:|---|
| lld link vs GNU ld | 0.999x | noise |
| lld `--icf=all` | 1.001x | noise; no identical functions |
| lld `--sort-section=name` | identical binary | no effect |
| GNU ld `--sort-section=name` | 1.000x | no effect |
| BOLT `-icf=1` | 1.002x vs BOLT | no effect |
| BOLT `-align-functions=64` | same `.text` bytes | no effect |
| BOLT `-hugify` | build fails | same JITLink GOT bug |

All lld flag combinations produced byte-identical binaries (`sha256
26207104...`); none reaches the 1% keep bar.  `--emit-relocs` is required only
for BOLT, and leaves `.text` unchanged.

## Correctness

Full-image UART golden, halt PC, halt code and cycle count are unchanged by
BOLT on all three images:

| image | UART golden | cycles plain = BOLT |
|---|---|---|
| microbench | `0a299bbf...` | 1,510,403 |
| variant 4x | `9a43e64a...` | 1,685,195 |
| CoreMark5 | `ee94ccc0...` | 5,889,515 |

Every timed run passed the same check; `wall/user` stayed at 1.000-1.001.

## Release

`release/build.sh --bolt` is opt-in and leaves the default path byte-for-byte
unchanged.  It relinks with `-Wl,--emit-relocs`, obtains fdata from
`BOLT_DATA` if set, otherwise records `TRAIN_IMAGE` for `BOLT_RUNS` runs at
`BOLT_FREQ` samples/s (root or passwordless sudo, `perf` + `perf2bolt` +
`llvm-bolt` required), then applies the recipe and writes the final `$BIN`.
End-to-end validation of the actual script (model regenerated, 15 runs,
2.94M samples, CFG discontinuity 18.75%) gives 3.075 s vs 3.960 s plain,
1.281x, UART golden; it matches the hand-built candidate (1.273x) within
noise.  Output: 624,229 B hot + 402,750 B cold + 1,004,785 B old.

BOLT output is sparse (~2.1 MB on disk for a 6.3 MB apparent size); do not
`strip`/`cp -a` it before packaging if the sparse hole matters.  It is
workload-specific in the same way PGO is.

## Reproduction

```sh
bench/p11_train.sh out/bolt/plain.rel IMAGE out/bolt/plain 15 50000
llvm-bolt out/bolt/plain.rel -data out/bolt/plain.fdata \
  -reorder-blocks=ext-tsp -reorder-functions=hfsort \
  -split-functions -split-all-cold -o out/bolt/plain.bolt
python3 bench/p6_ab.py --baseline out/plain/npc \
  --candidate out/bolt/plain.bolt --rounds 5 --cpu 19 \
  --out bench/results/p11/final-plain
```
