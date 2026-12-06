# P14b: rescan codegen parameters on the P14 casefold model

Date: 2026-12-06. Branch `p14b`, worktree
`/home/abc/gsim-sv-proto-p14b`, base master `a9a0ab7` (P14 and the P14b
g128 default merged). The P14 g192 gate results were not modified.

## TL;DR

The P14 `casefold` model changed shape enough that the old g192/chunk4 point
is no longer optimal. Rescanning group cap, settle-chunk and activation
selects **g128 / settle-chunk 4 / maskor**:

| comparison | rounds | speedup vs g192/4/maskor | bit-identical |
|---|---:|---:|---|
| 200k prefix, clean paired | 4 | **1.0275** (min 1.0194, max 1.0320) | yes |
| full NPC, plain LTO | 5 | **1.0233** (min 1.0204, max 1.0267) | yes |
| full NPC, clang PGO retrained | 5 | **1.0222** (min 1.0121, max 1.0249) | yes |

The final same-session gate then ran GSIM against the g128 binaries:
PGO **2.6588 s** vs GSIM 2.8286 s (**1.0639x, 6.0% less wall**, disjoint
5-round intervals); BOLT g128 **2.7682 s** (**1.0218x**, also disjoint);
plain 3.4900 s (0.8105x). PGO g128 is therefore confirmed faster than GSIM
in one interleaved gate, not by cross-session projection. A same-binary PGO
control was 1.0014x. Chunk 8 won the plain screen but lost after PGO
retraining (1.0035x); chunk 2 PGO was 1.0134x. Branch activation and caps
>= 224 regressed and were not promoted.

Release default is updated to g128 / chunk 4 / maskor. The full image,
200k prefix, variant 4x and CoreMark 5 UART outputs of the PGO candidate are
bit-identical to the goldens; halt PC/code and cycle counts match.

## Model shape

P14 P14-B removed 23,436 live v1 ops from MULGPC case muxes:

| metric | old model | P14 casefold |
|---|---:|---:|
| v1 ops / vars | 98,475 / 23,013 | 74,809 / 19,082 |
| EIR F | 126,536 | 79,531 |
| EIR M | 9,324 | 9,208 |
| groups at g192 | 795 | 525 |
| cut edges at g192 | 24,553 | 22,972 |
| plain `.text` | 1,004,785 | 906,337 |

The old optimum was chosen at g192/chunk4/maskor on the 795-group model, so
the group count, per-group work and settle layout all needed a fresh scan.

## Protocol

- Builds: `flock /home/abc/gsim-probe/build.lock`,
  `memguard.sh 8 -- <step>`, one step at a time.
- Runs: `flock /home/abc/gsim-probe/bench.lock`,
  `memguard.sh 6 -- taskset -c 23 <binary> <image> [cycles]`.
- Screen/full builds are the release plain flags
  `clang++ -O3 -std=c++17 -flto`.
- PGO builds use the release PGO flags
  `clang++ -O3 -std=c++17 -march=x86-64-v3` (no LTO), trained on the first
  200,000 cycles of the primary microbench image.
- Full A/B: base/cand/cand/base, order reversed on alternate rounds, 5
  rounds, `sum(base)/sum(cand)`. A run is dropped if `wall/user >= 1.12` or
  the UART golden differs.
- P17 was rebuilding during this work; all steps serialized on the shared
  locks and no lock was bypassed or nested.

The first 36-point screen used the P14 `p14_ab`-style polling loop, which
perturbs a 0.55 s prefix run and compressed the maskor wall differences to
1.0000-1.0005. That screen is still valid for the large negatives (branch,
caps >= 224), but the maskor ranking below comes from a second clean paired
screen that blocks on the child instead of polling `/proc/meminfo`; memguard
already gates on free memory. The same-binary control and the PGO control
show the clean harness bias is 0.1%.

## Prefix screen

All 36 points (6 caps x 3 chunks x 2 activations) were built and run at
200k cycles and were bit-identical. Branch activation is 8-15% slower in
the first screen and was dropped. Caps >= 224 are slower in both screens.
The clean 4-round paired screen over the 18 maskor points:

| config | groups | .text | wall base s | wall cand s | speedup | min/max |
|---|---:|---:|---:|---:|---:|---|
| g128-c4-maskor | 761 | 950743 | 0.5418 | 0.5274 | **1.0275** | 1.0194/1.0320 |
| g128-c8-maskor | 761 | 952407 | 0.5425 | 0.5346 | 1.0195 | 0.9856/1.0275 |
| g128-c2-maskor | 761 | 954503 | 0.5403 | 0.5315 | 1.0158 | 1.0092/1.0243 |
| g96-c8-maskor | 1008 | 966855 | 0.5429 | 0.5379 | 1.0093 | 1.0028/1.0244 |
| g160-c8-maskor | 631 | 923047 | 0.5446 | 0.5412 | 1.0051 | 1.0021/1.0251 |
| g96-c4-maskor | 1008 | 966567 | 0.5426 | 0.5433 | 1.0007 | 0.9912/1.0229 |
| g192-c2-maskor | 525 | 903617 | 0.5444 | 0.5454 | 0.9977 | 0.9939/1.0026 |
| g192-c8-maskor | 525 | 913585 | 0.5445 | 0.5458 | 0.9975 | 0.9817/1.0144 |
| g160-c4-maskor | 631 | 919719 | 0.5426 | 0.5448 | 0.9963 | 0.9864/1.0034 |
| g160-c2-maskor | 631 | 922471 | 0.5431 | 0.5497 | 0.9902 | 0.9874/0.9951 |
| g96-c2-maskor | 1008 | 994407 | 0.5307 | 0.5416 | 0.9814 | 0.9730/0.9941 |
| g224-c4-maskor | 462 | 901183 | 0.5479 | 0.5682 | 0.9670 | 0.9470/0.9736 |
| g224-c2-maskor | 462 | 900303 | 0.5424 | 0.5644 | 0.9586 | 0.9547/0.9689 |
| g224-c8-maskor | 462 | 905791 | 0.5431 | 0.5726 | 0.9486 | 0.9390/0.9644 |
| g256-c2-maskor | 405 | 892657 | 0.5475 | 0.5859 | 0.9346 | 0.9212/0.9447 |
| g256-c4-maskor | 405 | 896193 | 0.5446 | 0.5843 | 0.9340 | 0.9268/0.9363 |
| g256-c8-maskor | 405 | 901185 | 0.5483 | 0.5866 | 0.9321 | 0.9281/0.9371 |

Cap 128 wins by 1.8-2.7% over g192. Caps 224/256 lose 4-7%: fewer, larger
groups amplify maskor activation. Within cap 128 the chunk ranking is
c4 > c8 > c2 on the prefix. Branch activation (initial screen, polling
harness) measured 0.846-0.917 wall speedup for every cap, consistent with
the Stage 4b branch penalty, and was not carried to full A/B.

## Full NPC A/B (plain LTO)

5 interleaved rounds for every maskor point (all bit-identical). The base
column varies by a few tenths of a percent because each candidate's A/B was
a separate same-session trial; the ratio is paired.

| config | groups | .text | wall base s | wall cand s | speedup | min/max |
|---|---:|---:|---:|---:|---:|---|
| g128-c8-maskor | 761 | 952407 | 3.6284 | 3.5369 | **1.0252** | 1.0160/1.0341 |
| g128-c4-maskor | 761 | 950743 | 3.5957 | 3.5140 | **1.0233** | 1.0204/1.0267 |
| g128-c2-maskor | 761 | 954503 | 3.5846 | 3.5142 | 1.0200 | 1.0085/1.0248 |
| g96-c8-maskor | 1008 | 966855 | 3.5804 | 3.5392 | 1.0115 | 1.0084/1.0158 |
| g96-c4-maskor | 1008 | 966567 | 3.6075 | 3.5900 | 1.0043 | 0.9839/1.0064 |
| g192-c2-maskor | 525 | 903617 | 3.5869 | 3.5833 | 1.0035 | 0.9973/1.0072 |
| g160-c8-maskor | 631 | 923047 | 3.5719 | 3.5669 | 1.0034 | 1.0008/1.0064 |
| g160-c4-maskor | 631 | 919719 | 3.5937 | 3.5847 | 1.0023 | 0.9995/1.0047 |
| g192-c8-maskor | 525 | 913585 | 3.5744 | 3.5927 | 0.9957 | 0.9938/0.9995 |
| g160-c2-maskor | 631 | 922471 | 3.5926 | 3.6206 | 0.9920 | 0.9876/0.9971 |
| g96-c2-maskor | 1008 | 994407 | 3.6300 | 3.7494 | 0.9707 | 0.9121/0.9862 |
| g224-c4-maskor | 462 | 901183 | 3.5817 | 3.7324 | 0.9610 | 0.9577/0.9631 |
| g224-c8-maskor | 462 | 905791 | 3.5803 | 3.7346 | 0.9570 | 0.9532/0.9642 |
| g224-c2-maskor | 462 | 900303 | 3.5841 | 3.7499 | 0.9558 | 0.9507/0.9590 |
| g256-c4-maskor | 405 | 896193 | 3.5763 | 3.8483 | 0.9297 | 0.9224/0.9313 |
| g256-c2-maskor | 405 | 892657 | 3.5790 | 3.8695 | 0.9250 | 0.9245/0.9272 |
| g256-c8-maskor | 405 | 901185 | 3.5984 | 3.8927 | 0.9244 | 0.9196/0.9384 |

g128/chunk4 has the tightest minimum of the three cap-128 points
(1.0204 vs 1.0085-1.0160), so it is the safer choice even though chunk8 is
0.2% higher in the median.

## PGO retrain

PGO was retrained on the 200k primary microbench profile for the three
cap-128 chunks, plus a copy of the existing g192 PGO binary as a control.
A/B: 5 interleaved rounds, full image, same bench.lock.

| PGO build | `.text` | base median s | cand median s | speedup | min/max |
|---|---:|---:|---:|---:|---|
| g192/4 (control, same bytes) | 1,090,041 | 2.7561 | 2.7575 | 1.0014 | 0.9868/1.0066 |
| g128/4 | 1,103,081 | 2.7541 | **2.7003** | **1.0222** | 1.0121/1.0249 |
| g128/2 | 1,538,009 | 2.7597 | 2.7212 | 1.0134 | 1.0076/1.0158 |
| g128/8 | 1,119,273 | 2.7352 | 2.7198 | 1.0035 | 1.0006/1.0094 |

Chunk 8 loses its plain-LTO win after retraining; this matches the P10
autotune warning that the model has no layout term and LTO/PGO can invert
the chunk ranking. Chunk 4 is the only cap-128 point that is >= 1% faster in
both plain and PGO builds, so it is the release default.

Absolute reference: P14 release table reported PGO g192 at 2.7797 s. This
session's g192 PGO measured 2.7541 s in the same A/B; applying the measured
1.0222x ratio to the 2.7797 s reference gave a 2.7196 s projection. The
final gate below replaced that projection with a direct same-session
measurement (2.6588 s vs GSIM 2.8286 s).

## Correctness

Every screen/full/PGO run compared the UART bytes against the frozen golden.
The selected PGO g128/4 binary was additionally run on all three images:

| image | cycles | halt PC | UART sha256 | UART |
|---|---:|---|---|---|
| primary microbench | 1,510,403 | `0x80003aa6` | `0a299bbf...7b76e5e` | match |
| variant 4x | 1,685,195 | `0x800017a6` | `9a43e64a...f47643` | match |
| CoreMark 5 | 5,889,515 | `0x80001daa` | `ee94ccc0...b2ce35` | match |

The group cap only changes partitioning and code layout, not the EIR or the
evaluated operations, so the bit-identical result is expected; it was still
checked on every measured run rather than assumed.

## Final gate (g128 vs GSIM)

Same harness as P14: one `bench.lock` per image, core 23, `memguard.sh 6`,
`wall/user < 1.15`, every run checked for UART, halt PC/code and cycles.
Primary used 5 interleaved rounds over GSIM/plain/BOLT/PGO; variant and
CoreMark used 3 interleaved rounds over GSIM/BOLT/PGO. The BOLT binary was
built from the g128 model with `-Wl,--emit-relocs`, a fresh 15-run / 50 kHz
profile of that binary (2.80 M samples), and `ext-tsp + hfsort +
split-all-cold`; the profile files were deleted after the gate.

| image | build | wall s | min/max | vs GSIM |
|---|---|---:|---|---:|
| primary | GSIM | 2.8286 | 2.7980/2.8617 | 1.000x |
| primary | plain g128 | 3.4900 | 3.4479/3.5004 | 0.8105x |
| primary | BOLT g128 | 2.7682 | 2.7550/2.7723 | 1.0218x |
| primary | PGO g128 | **2.6588** | 2.6293/2.6867 | **1.0639x** |
| variant 4x | GSIM | 3.1733 | 3.1705/3.1845 | 1.000x |
| variant 4x | BOLT g128 | 3.1748 | 3.1725/3.1821 | 0.9995x |
| variant 4x | PGO g128 | **3.0538** | 3.0250/3.0613 | **1.0391x** |
| CoreMark 5 | GSIM | 10.6945 | 10.6707/10.7712 | 1.000x |
| CoreMark 5 | BOLT g128 | **10.5145** | 10.5128/10.5472 | **1.0171x** |
| CoreMark 5 | PGO g128 | **10.0053** | 9.9745/10.0577 | **1.0689x** |

Primary: PGO 2.6293-2.6867 and BOLT 2.7550-2.7723 are both disjoint from
GSIM 2.7980-2.8617. PGO is 6.0% less wall than GSIM (1.0639x) and BOLT 2.1%
less (1.0218x). Variant: PGO is disjoint at 1.0391x; BOLT ties GSIM
(0.9995x, overlapping intervals). CoreMark: both disjoint, PGO 1.0689x and
BOLT 1.0171x. This is a same-session confirmation that PGO g128 beats GSIM;
no cross-session projection is needed.

## Decision

- Ship **g128 / settle-chunk 4 / maskor**.
- Current best remains **clang PGO g128**: 2.6588 s primary, 1.0639x vs GSIM
  (6.0% less wall), 5-round intervals disjoint. BOLT g128 is 1.0218x and
  also disjoint; plain g128 is 0.8105x.
- `release/build.sh` now defaults `GROUP_FILE` to
  `out/eir/npc.groups.g128.json` and codegen to `--cap 128`.
- The g192 group file stays for P14 reproduction but is not the default.
- P14 g192 results and gate were left untouched.
- No change to `gen/eir/*` defaults, `--autotune` calibration, or the
  codegen source: this is a parameter/default-only change, not a new pass.

## Artifacts

- `out/eir/npc.eir.json` (sha256 `87dd9d16...a9e576`, byte-identical to P14)
- `out/eir/npc.groups.g128.json` (761 groups, 25,034 cut edges, sha256
  `e566f93c...44e93f`)
- `out/p14b/sweep/` (36 models + binaries), `out/p14b/sweep/build.json`
- `out/p14b/pair2-maskor/pair.json` (clean prefix screen)
- `out/p14b/pair-full/pair.json` (plain full A/B)
- `out/p14b/pair-pgo/pair.json`, `out/p14b/pair-pgo-c2/pair.json` (PGO)
- `out/p14b/gate/bolt-g128/npc` (BOLT binary, sha256 `28cf69b9...f3411`)
- `out/p14b/gate/{primary,variant,coremark5}/gate.json`
- `bench/p14b_build.py`, `bench/p14b_pair.py`, `bench/p14b_screen.py`,
  `bench/p14b_pgo.py`, `bench/p14b_gate.py`
- `model.cpp` g128/4: 5,762,548 B, sha256 `65183ac3...27c847e`

## Reproduce

```sh
# all 36 codegen points (EIR, six group files, 36 models/binaries)
python3 bench/p14b_build.py --out out/p14b/sweep --sweep

# clean 200k prefix screen over the maskor points
python3 bench/p14b_pair.py \
  --base out/p14b/sweep/models/g192-c4-maskor/npc \
  --candidates out/p14b/sweep/build.json --activation maskor \
  --rounds 4 --out out/p14b/pair2-maskor

# full plain A/B
python3 bench/p14b_pair.py \
  --base out/p14b/sweep/models/g192-c4-maskor/npc \
  --candidates out/p14b/sweep/build.json --activation maskor \
  --rounds 5 --full --out out/p14b/pair-full

# retrain PGO and A/B against the P14 g192 PGO binary
python3 bench/p14b_pgo.py --model out/p14b/sweep/models/g128-c4-maskor/model \
  --out out/p14b/pgo/g128-c4/npc
python3 bench/p14b_pair.py \
  --base /home/abc/gsim-sv-proto-p14/out/pgo-casefold/npc \
  --candidates out/p14b/pgo-candidates.json --activation maskor \
  --rounds 5 --full --out out/p14b/pair-pgo

# BOLT g128: relocatable rebuild + fresh profile of THIS binary, then delete it
B=out/p14b/gate/bolt-g128
IMG=/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin
clang++ -O3 -std=c++17 -flto -Wl,--emit-relocs \
  -I out/p14b/sweep/models/g128-c4-maskor/model \
  out/p14b/sweep/models/g128-c4-maskor/model/model.cpp bench/npc_main.cpp \
  -o $B/npc.emitrelocs
sudo perf record -e cycles:u -F 50000 -o $B/perf.data -- bash -c \
  'for _ in $(seq 1 15); do taskset -c 23 "$1" "$2" >/dev/null 2>&1 || true; done' \
  _ $B/npc.emitrelocs "$IMG"
perf2bolt $B/npc.emitrelocs -p $B/perf.data -o $B/bolt.fdata -ba --strict=0
llvm-bolt $B/npc.emitrelocs -data $B/bolt.fdata -reorder-blocks=ext-tsp \
  -reorder-functions=hfsort -split-functions -split-all-cold -o $B/npc
rm -f $B/perf.data $B/bolt.fdata $B/npc.emitrelocs

# final gate (primary; variant/CoreMark use --names gsim,pgo,bolt --rounds 3)
python3 bench/p14b_gate.py --rounds 5 --image "$IMG" \
  --golden 0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e \
  --cycles 1510403 --out out/p14b/gate/primary
```

## Memory

Build peak RSS was 413,080 KB for the 36-point sweep and 416,836 KB for a
PGO profile-generate compile; model runs peaked at 136,xxx KB. The lowest
MemAvailable observed was 12.4 GB during the sweep (P17 rebuilding in
parallel) and 14.3 GB during PGO; the 8 GB build / 6 GB run guards were
never approached.
