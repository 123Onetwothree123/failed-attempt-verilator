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

# P15 status: execution model v2 design

Date: 2026-12-06. Branch `v2-design`, worktree `/home/abc/gsim-sv-proto-v2`,
base master `3a1f501` (P7 frozen defaults + P8 release builds). Owner: P15.

## State: design complete; implementation not started

Deliverable: `V2-DESIGN.md` plus a non-product interface skeleton.  No product
code and no default codegen changed; master untouched.

## Recommendation in one screen

- Reject **V2-A** (predicate sharing): it is the already-measured P7 b4f4
  experiment (A -14.3%, 200k prefix +0.11%).  Sharing a cheap eq/mux replaces a
  2-op recompute with a load plus N activation broadcasts.
- Reject **V2-B** (small groups + per-group functions): P9 g48/g64/g96 =
  0.688x/0.864x/0.925x, g192 function form 0.993x.  Also GSIM's
  `SuperNodeMaxSize=35` counts *nodes* (~238 ENodes/unit), not 20-50 ops.
- **V2-C** LUT is dead (P12: <=6-bit support = 0.35% of static ops); keep only
  lazy-arm inlining (P12: 6.49% of A).
- **V2-D is the only execution-model candidate left**: keep g192 groups but
  drop comb activity bits (87.8% of static ops already execute every cycle),
  double-buffer registers, keep activity only for fwrite/display sink gates.
  Instruction count is a wash (~32.5k vs ~31-33k/step); the bet is on removing
  data-dependent compares/broadcasts and ~25% of `.text`.
- Run it as a 2-day spike with G1/G2 kill gates, not a 5-day commitment.
  Planning median: plain **3.25 s**, PGO **2.55 s**.  P(plain <= 3.0) ~25%,
  P(PGO <= 2.5) ~45%.

## New read-only measurements (P15)

- `bench/v2_analysis.py` -> `bench/results/v2/census.json`:
  91.6% of tree ops are <=8 bit, 52.5% are 1 bit; 5,201 fields; 1,083 field
  evals/cycle; field activation overhead ~8.5-10k ops/cycle (40-47% of A).
- `bench/v2_case_census.py` -> `bench/results/v2/case.json`:
  **8,188 case chains** = 55,608 eq+mux ops (**43.9% of F**); 95.6% all-const;
  dynamic switch/table saving **17.9% / 11.8% of A**; L>=8 chains alone are
  5.5% of A in 139 sites.
- E3 warning: `gen/eir/opt.py` reports F 126,536 -> 47,414 and M 9,324 -> 5,262,
  but the model is **not bit-identical** on the 200k prefix (banner byte 71).
  `--no-inline --no-extract` is bit-identical but changes almost nothing.
  The reduction comes from the re-cut stage, which is currently unsound; the
  47k figure must not be used as a v2 target until fixed.

## Artifacts

- `V2-DESIGN.md`: sections A-G (architectures, decision tree, reuse, 5-day
  milestones, risks, interfaces, new measurements).
- `gen/v2/{README.md,IR.md,pipeline.py,codegen.py,__init__.py}`: interface
  skeleton; `plan()`/`emit()` raise `NotImplementedError`.
- `tests/v2_smoke.py`: PASS (inputs load, skeleton refuses to emit).
- `bench/v2_analysis.py`, `bench/v2_case_census.py`.

## Gates for the next agent

- G1 (M1): 200k UART identical; F down >=10%; prefix >=+2%.
- G2 (M2): ungated 200k identical; prefix >=+8% vs frozen plain; `.text` not
  larger.  Below +4%: stop ungated and fall back to v1 + normalization.
- G3 (M3): full + image2 golden; plain >=1.15x, PGO >=1.08x.
- G4 (M4): only switch the default if plain <=3.0 and PGO <=2.5.

## Compliance

- Core 12; builds under `flock /home/abc/gsim-probe/build.lock`; all temp
  models under `/tmp/opencode/v2`; no long benchmarks.
- No master change, no default codegen change, no PR.

---

# P15 result: M1 measured, G1 failed, M2 closed

Date: 2026-12-06. Branch `v2-design`, base `3a1f501`. Default v1 generator
output is byte-identical (`cmp` model.cpp/model.h against the pre-change
build); master untouched.

## Gates

| gate | requirement | result | verdict |
|---|---|---|---|
| G1 correctness | 200k + fixtures bit-identical | 200k `1d40202d...`, full `0a299bbf...`, fixtures 14/14 | PASS |
| G1 F | F down >=10% | **126,536 -> 108,757 (-14.05%)** | PASS |
| G1 wall | prefix >=+2% | **0.980x (both), 0.986x ext, 0.991x case** | **FAIL** |
| G2 | ungated +8% | ungated lower-bound probe 4.28x **slower** | **CLOSED (premise false)** |

Per the pre-registered decision tree: G1 wall failed -> stop, do not start M2.

## M1 numbers (3 interleaved rounds, core 12, clang -O3)

| build | 200k s | vs ref | full s | vs ref | `.text` B |
|---|---:|---:|---:|---:|---:|
| frozen ref | 0.5512 | 1.000 | 3.948 | 1.000 | 1,071,733 |
| ext-fold only | 0.5592 | 0.986 | 4.0005 | 0.987 | 1,062,469 |
| case switch only | 0.5562 | 0.991 | 3.9741 | 0.993 | 1,023,678 |
| both | 0.5625 | 0.980 | 3.952 | 0.999 | 1,011,021 |

Dynamic A (200k, `--profile`): 19,693.7 -> 17,994.6 (**-8.63%**).
Structure: fields 5,201 -> 4,861, groups 795 -> 683, active words 100 -> 86.
Case pass: 171 chains, 7,520 ops -> 171. Ext-fold: 12,243 zext removed.

**A -8.6% bought ~0 wall.** The wall is dominated by per-step fixed cost and
code layout, not tree ops. Full `--act-all` probe (all groups every step, still
paying field overhead): 0.566 s -> 2.423 s on 200k (**4.28x slower**), so
ungated cannot pass G2 even after removing all field compare/broadcast.

## Retained change

`gen/eir/opt.py`: `_new_comb` used `len(nodes)` as the next id; CSE/DCE can
remove nodes first, so the id collides with a live node and extraction silently
redirects leaves. Fix: `max(id)+1`. Regression test
`tests/eir_opt/test_opt.py::test_new_comb_avoids_id_collision`; the new
`tests/v2_equiv.py` runs flatten+interp on 17 fixtures.
After the fix E3's real effect is only F -3.8% (not the bogus -62.5%).

## Not retained (negative / measurement only)

`gen/v2/passes.py` (ext-fold, case switch), the `--v2-cases` emitter path and
the `--act-all` probe stay on this branch only; none is on a default path.
