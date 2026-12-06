# P11 status: BOLT post-link optimization

Branch `p11`, worktree `/home/abc/gsim-sv-proto-p11`, base master `3a1f501`
(model source `da14bec0...`, plain LTO 3.889 s / PGO+v3 2.927 s reference).
No upstream/PR work. Measurement: core 19, `bench.lock`, `wall/user < 1.15`;
builds `build.lock`, `-j2`.

## Environment

- `llvm-bolt` 23.1.5 (also tried 23.1.3/23.1.4 from the Arch archive: same bug).
- `perf` 7.3.7 installed with `sudo pacman -S perf`; `perf record` works as
  root. `cycles:u` resolves to the software `task-clock:u` event on this host
  (no hardware PMU / no branch-stack support), so `perf2bolt -ba` (basic IP
  samples, no brstack) is the only usable profile source.
- BOLT **instrumentation mode does not work** on this build: JITLink rejects
  `RequestGOTAndTransformToPCRel32GOTLoadRelaxable` for every x86-64 binary
  (PIE, non-PIE, static, hello-world). Rewriting relaxable GOTPCREL relocations
  to plain GOTPCREL did not help. Instrumentation is therefore skipped; every
  BOLT result below uses perf2bolt fdata.

## Results so far (full microbench, 1,510,403 cycles, UART matches)

| build | wall s | vs plain | `.text` B | profile |
|---|---:|---:|---:|---|
| plain clang `-O3 -flto` | 3.866 (5 rounds) | 1.000 | 1,004,785 | -- |
| BOLT, 1 run / 4 kHz samples | 3.687 | 1.037 | 469,862 hot + 563,962 cold | 15k samples |
| BOLT, 1 run / 50 kHz | 3.278 | 1.187 | 576,306 + 455,782 | 210k samples |
| BOLT, 6 runs / 50 kHz | 3.075 | 1.256 | 613,727 + 413,823 | 1.26M samples |
| **BOLT, 15 runs / 50 kHz** | **3.040 (5 rounds)** | **1.270** | **622,640 + 404,343** | **3.19M samples** |
| PGO+v3 | 2.87-3.01 | 1.32 | 1,433,305 | -- |
| PGO+v3 + BOLT (15 runs) | 3.303 (3 rounds) | 0.890 vs PGO | 656,374 + 455,022 | 2.37M samples |

PGO + BOLT is a 10% regression and does not stack. BOLT block reordering alone
(`-reorder-blocks=ext-tsp`), blocks+split, and blocks+split+hfsort all regress
PGO by 10-12%; the PGO profile quality reported by BOLT is 100% CFG
discontinuity, unlike plain (17%). PGO remains the fastest single build.
A full-run PGO control (instead of the 200k prefix) was 1.007x in 5 rounds
(below 1%, not kept), and BOLT on it still regressed to 0.893x, so the
prefix/full profile mismatch is not the cause.

Plain BOLT component screen (2 rounds, same baseline):
block reorder only 1.269x, split only 1.145x, function reorder only 1.013x,
full blocks+split+hfsort 1.257x (3.03 s), cdsplit 1.271x, ICF 1.259x,
cdsort 1.254x, no function reorder 1.210x, reg-reassign 1.232x.  A direct
3-round A/B against the full candidate puts every component variant at
0.996-1.002x: block reordering carries almost the whole win, split adds a
little, function reordering/ICF/alignment are noise.  Keep the full recipe
(`-reorder-blocks=ext-tsp -reorder-functions=hfsort -split-functions
-split-all-cold`).

## Cross-image

Variant image `bench/data/microbench_variant_test4x.bin` (golden `9a43e64a...`),
10 full runs at 50 kHz = 2.42M samples.  On microbench:
micro-trained BOLT 1.269x, variant-trained BOLT 1.261x (transfer keeps 99% of
the gain).  On variant: micro-trained 1.266x, variant-trained 1.259x.  Training
image barely matters; the layout win transfers both ways.  CoreMark5 (different
workload, golden `ee94ccc0...`): micro-trained 1.283x (14.63 -> 11.40 s),
variant-trained 1.263x; the win is workload-shape broad, not microbench-specific.

## Release

`release/build.sh --bolt` implemented and validated end-to-end (15 runs,
2.94M samples): `out/release-bolt/npc` is 3.075 s vs 3.960 s plain in a
3-round screen (1.281x, golden), matching the hand-built candidate.  It
relinks with `-Wl,--emit-relocs`, uses `BOLT_DATA` or records `TRAIN_IMAGE`,
then applies BOLT; default path unchanged.  Keep the sparse BOLT output
as-is; `strip` destroys the sparse hole and does not change `.text`.

## Notes

- A P10 autotune job self-deadlocked holding `bench.lock` (nested `Locks(
  BENCH_LOCK)`: `ab_full` is called inside `with Locks(BENCH_LOCK)` and itself
  locks the same file on a second fd).  Fixed on `p10`: nested locks raise,
  every wait is capped at 600 s, and a process-wide `autotune.lock` allows
  one tuner.

## P10: cost model and compile-time autotune (opt-in, negative on wall)

Branch `p10`, base `e06d445` merged with P8 release `3a1f501` and P11 BOLT.
`release/build.sh --autotune [--budget S]` reduces a 210-point codegen
parameter pool with the model, screens 8 candidates on a 200k prefix, and
decides the top two on a full-image A/B plus a 15-round `confirm`.  The
default path is unchanged; `--autotune` and `--bolt` are mutually exclusive.

- Model: 5-term NNLS, out-of-sample mean 2.3% / max 3.8%; top-1 0/2 and
  top-2 0/2 on the LTO candidate sets, so it only reduces the pool.
- Primary: best confirmed 1.0088x (chunk2, 15 rounds); variant: 1.0015x.
  No image reaches 1%; both are non-regressing and bit-identical.  Default
  g192 stays.  The 3-5 round screen can show +1-2% from host noise; only
  `confirm` counts.
- BOLT does not stack: plain+BOLT is 1.259x, but chunk2 on top of BOLT is
  only 1.0042x primary / 1.0038x variant.  Ship BOLT; keep autotune as a
  tool.
- Autotune work 120.6 s primary / 132.8 s variant, under the 600 s budget;
  lock waits reported separately.  Peak child RSS 541 MB (perf2bolt), 144 MB
  (npc); minimum MemAvailable 8 GB.
- Artifacts: `AUTOTUNE.md`, `P10-PROGRAM.md`, `P10-REPORT.md`, tools in
  `bench/p10_*.py`, raw JSON in `bench/results/p10/`.

---

# P14 status: case/one-hot normalization

Date: 2026-12-06. Branch `p14`, worktree `/home/abc/gsim-sv-proto-p14`,
base P13 `8799d57`. Full report: `P14-REPORT.md`.

## State: complete; gate passed by P14-B

| item | full NPC | prefix | second image | action |
|---|---:|---:|---:|---|
| P14-B `casefold` (B2) | **+7.89%** | +4.34% | +6.15% | **KEEP** opt-in |
| P14-B predicate extraction | -8.6% vs B2 | - | - | not shipped |
| P14-A `extfold` alone | -0.2% | - | - | opt-in only |
| P14-A+B | -4.2% vs B2 | - | - | not shipped |
| P14-C | no candidates | - | - | negative |

B2 on the frozen N1 IR: v1 98,475 -> 74,809 ops (vars 23,013 -> 19,082);
EIR F 126,536 -> 79,531
(-37.1%); M 9,324 -> 9,208; groups 795 -> 525; cut 24,553 -> 22,972;
`.text` 1,004,785 -> 906,337. Casefold removes 3,906 identity casez chains
(23,436 eq/mux ops); DCE drops 3,931 case wires.

Full NPC is 7 both-order interleaved rounds (median 1.0789, min 1.0444, max
1.1068, all `wall/user < 1.06`). Same-binary control: 1.0007 (0.994-1.013).
Prefix is 5 rounds; second image `coremark5` is 3 rounds.

P14-A removes 12,141 zext (F 114,450, -9.55%) but is wall-neutral, and with B
it is 4.2% slower than B alone because the removed casts were materialization
boundaries (executed ops/cycle 16,484 vs 16,299). P14-C census after B:
dead/duplicate/constant candidates 0; 2 non-identity full case chains remain;
`patterns`/`bits` change <0.03%. Counting from the raw extract, N1 DCE plus
casefold is 163,621 -> 74,809 = -54.3%, above GSIM's -52.6%.

## Reproduce

```sh
python3 -m gen.opt.run_opt \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/b2.opt.ir.json \
  --passes casefold,fold,simplify,cse,dce
python3 bench/p14_build.py \
  --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
  --out out/p14/mem-b2 --passes casefold,fold,simplify,cse,dce
python3 bench/p14_ab.py --baseline out/p14/mem-base/npc \
  --candidate out/p14/mem-b2/npc --rounds 7 --cpu 23 \
  --out bench/results/p14/final3-full-base-b2
```

Tests: `python3 tests/expr/run_tests.py` and `python3 tests/run_all.py` PASS.

## Memory

All builds `memguard.sh 8`, all runs `memguard.sh 6`, one at a time under
`build.lock`/`bench.lock`. Model peak RSS 136,076 KB; build peak RSS
499,484 KB (baseline compile); lowest MemAvailable 9.15 GB.

## Default recommendation

Casefold is safe and worth making the default normalization, but P14 leaves
the shipped `out/eir/npc.eir.json` and release artifacts untouched (opt-in).
To adopt it, re-freeze the N1-derived IR/EIR/groups with the pass and rerun the
release gate.

---

## P14 closeout: default and combined gate

`casefold` is the default model source. Frozen artifacts:
`out/stage1/npc-n1-casefold.ir.json` (74,809 ops), `out/eir/npc.eir.json`
(F=79,531 M=9,208), `out/eir/npc.groups.g192.json` (525 groups).
`model.cpp` is 5,574,220 B, sha256
`09339be5...b9337c`; prefix/full/CoreMark5 are bit-identical and the P14
differential suite passes. `pipeline.py` lists casefold in the default
registry; extfold stays opt-in.

| config | microbench | variant 4x | CoreMark 5 | vs GSIM primary |
|---|---:|---:|---:|---:|
| plain + casefold | 3.6612 | 4.1746 | 13.9594 | 0.785x |
| BOLT + casefold | 2.8752 | 3.2625 | 10.8602 | 0.999x |
| PGO + casefold | **2.7797** | **3.1565** | **10.4795** | **1.033x** |
| GSIM | 2.8722 | 3.2097 | 10.8843 | 1.000x |

PGO beats GSIM on the primary and CoreMark with non-overlapping intervals;
BOLT ties GSIM. PGO profile = primary 200k; CoreMark/variant are cross-image.
Release gate passed (PGO <= 2.83 s); `RELEASE.md`/`release/benchmark.md`
updated. Raw gate JSONs are under `bench/results/p14/gate-*`.
