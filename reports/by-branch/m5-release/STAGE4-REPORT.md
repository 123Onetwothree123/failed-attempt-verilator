# Stage 4/4b report: branchless activation breaks the plateau

Date: 2026-12-05/06. Owner: S4 lead. Base: master `47c82eb` (Stage 3 close;
Stage 2 code freeze `129fcea`); Stage 4b base master `b033698`. Lead worktrees
`/home/abc/gsim-sv-proto-s4lead` (`s4-lead`) and
`/home/abc/gsim-sv-proto-s4b-lead` (`s4b-lead`).

Status: **Gate met and extended.** Branchless field activation (`maskor`) cuts
full-NPC wall by 10.2-14.0% and raises the plain `-O3` ratio to **2.54x
Verilator** after Stage 4b. Stage 4b validated the lever on a second workload,
re-scanned the group cap (maskor moves the optimum from g320 to **g192**),
rejected a commit-path extension (-20.3%), and flipped `maskor` to the default.
The three other Stage 4 items (reset slow path, bit-level activation, op-class
cost model) remain measured negative results.

## 1. Headline

Same interleaved A/B, isolated core 6, same image, 3 rounds
(`bench/results/stage4/gate-matrix/O3/` and `bench/results/stage4/gate/ab/`).
The host runs faster than at Stage 3; the ratio is the stable number.

| build | wall s | vs Verilator | vs GSIM | cycles | correctness |
|---|---:|---:|---:|---:|---|
| Verilator | 12.602 | 1.00x | 0.224x | 1,510,403 | golden |
| GSIM | 2.819 | 4.47x | 1.00x | 1,510,403 | golden |
| Stage 2 frozen, plain `-O3` | 5.852 | 2.154x | 0.482x | 1,510,403 | golden |
| Stage 4, plain `-O3` + maskor, g320 | 5.257 | 2.397x | 0.536x | 1,510,403 | golden |
| **Stage 4b, maskor + g192 (default)** | **5.024** | **2.540x** | **0.571x** | 1,510,403 | golden |
| Gate (`>= 5%`, `<= 5.84 s`, `>= 2.24x`) | | **PASS** | | | |

Stage 4b final gate (`bench/results/stage4b/gate-clean/`, isolated core 6,
`wall/user <= 1.08`): Verilator 12.761 s, GSIM 2.870 s, candidate **5.024 s**,
**2.540x Verilator**, 0.571x GSIM, `.text` 1,457,185 B, model source
8,971,538 B.

Direct Stage 2 vs Stage 4 A/B, 3 rounds (`gate/ab`): baseline **5.8515 s**
(5.8117-5.8760), candidate **5.2517 s** (5.2245-5.2714), **1.1142x**
(10.25% lower wall). A separate 5-round confirmation gives **1.1139x**
(5.8281 s -> 5.2302 s, every round 1.106-1.126). Both have
`all_ok=true`, `isolated=true`, `wall/user ~= 1.00`.

For reference, the Stage 3 absolute numbers were 6.144 / 13.098 / 2.973 s
(2.132x). The host is ~5% faster now; the 2.132x -> 2.397x move is the lever,
not host drift. Applying the same measured **1.114x** to the Stage 3 6.144 s
baseline gives **~5.52 s**, still under the 5.84 s gate and above 2.37x, so
the gate does not depend on the current host state.

## 1b. Stage 4b: default, second image, and group rescan

### 1b.1 Second workload

A second NPC image was built from the same AM microbench source (a copy, so the
primary image is untouched):

- `BENCHMARK_LIST` reduced to `qsort, queen, fib, 15pz`; `REPEAT=4`;
  `ARCH=riscv64gc-npc`, `mainargs=test`; image
  `bench/data/microbench_variant_test4x.bin` (18,896 B, sha
  `607ab683...`), golden UART `bench/data/microbench_variant_test4x.uart`.
- It is a genuinely different mix and size: 1,685,195 cycles / 508,168
  instructions (vs 1,510,403 / 415,168), 310 B UART.
- branch and maskor produce **byte-identical UART** (`9a43e64a...`) and the
  same cycles/instructions/trap. Correctness is identical, not just
  functional.

Field change-rate, measured with P1's `--profile-nodes` model on the same
EIR/groups:

| image | field evals/cycle | field changes/cycle | field change-rate |
|---|---:|---:|---:|
| primary (test, 10 benchmarks) | 1,082.8 | 147.2 | **0.1359** |
| variant (4 benchmarks x4) | 1,085.0 | 144.3 | **0.1330** |

The eval-weighted change-rate distribution is nearly identical, so the second
workload does not stress maskor's unconditional store more than the first.

Isolated A/B, maskor vs branch, same image:

| comparison | rounds | baseline s | maskor s | speedup |
|---|---:|---:|---:|---:|
| variant, maskor+g320 vs branch+g320 | 3 | 6.7953 | 5.9880 | **1.1414x** |
| variant, same, confirmation | 5 | 6.9205 | 6.0919 | **1.1363x** |
| primary, maskor+g192 vs branch+g320 | 3 | 5.9840 | 5.1188 | **1.1626x** |
| variant, maskor+g192 vs branch+g320 | 3 | 6.9926 | 5.8547 | **1.1914x** |

All runs `all_ok=true`, `isolated=true`; no regression on either image.

### 1b.2 Commit-path maskor: reverted

The reg-commit loop was made branchless with the same masked-OR form, opt-in
`--activation-commit=maskor`. The reg change branch is taken only ~5.8-6.0% of
dirty commits and is strongly predictable, so the unconditional activation
loop costs far more than it saves:

| comparison | rounds | baseline s | commit-maskor s | speedup |
|---|---:|---:|---:|---:|
| primary, maskor+g320 vs +commit-maskor | 3 | 5.2572 | 6.5993 | **0.7975x (-20.3%)** |

The flag and code were reverted; only the negative result is recorded.

### 1b.3 maskor changes the group optimum: g320 -> g192

The Stage 2 group sweep was done under branchy activation and chose g320.
With maskor the check/entry cost is lower, so smaller groups become viable.
200k-prefix screen, 3 interleaved rounds, core 6, `bench.lock`:

| cap | prefix s | vs g320 |
|---|---:|---:|
| g64 | 0.7906 | 0.9275x |
| g96 | 0.7804 | 0.9396x |
| g128 | 0.7181 | 1.0212x |
| **g192** | **0.7003** | **1.0471x** |
| g256 | 0.7653 | 0.9582x |
| g320 | 0.7333 | 1.0000x |

Both >1% candidates went to full NPC. g192 wins:

| cap | full NPC baseline (g320) s | candidate s | speedup |
|---|---:|---:|---:|
| **g192** | 5.3729 | **5.1339** | **1.0469x** |
| g128 | 5.3541 | 5.2699 | 1.0160x |

New group metrics (maskor, full image, profile build):

| cap | groups | C | A ops/cycle | G checked/active |
|---|---:|---:|---:|---:|
| g320 | 518 | 23,092 | 25,082.9 | 194.7 / 103.7 |
| **g192** | **795** | **24,553** | **21,549.8 (-14.1%)** | **266.0 / 136.5 (+36.6% / +31.6%)** |

Smaller groups cut active work 14.1% at the cost of 36.6% more checks; under
maskor the net wall is 4.7% better. The g192 artifact is
`out/eir/npc.groups.g192.json` (sha `2b112c92...`).

### 1b.4 Default switch

All required conditions are met:

- Two images, both no regression: +11.4-16.3% (g320) and +16.3% (maskor+g192).
- Full NPC bit-identical: prefix/full golden on the primary image; byte-identical
  UART and cycles on the second image.
- Default output only changes shape: 13/13 EIR fixtures PASS; the default
  model with g192 groups is byte-identical to the maskor+g192 gate model
  (binary sha `55cdbb1b...`) and runs the golden image exactly.

Therefore `--activation` now defaults to `maskor` (`--activation=branch`
remains available for fallback), and the Stage 4b product group artifact is
g192. The default codegen output is no longer byte-identical to the Stage 2
`branch` model by design; it is the validated maskor+g192 model.

## 2. S4-B: branchless field activation (effective, 1.114x)

### 2.1 What changed

The frozen field update is:

```cpp
{ T _n = <expr>; if (_n != fv[fi]) { fv[fi] = _n; <activation ORs> } }
```

`_activate_lines` already batched successor targets by active word, so the only
remaining overhead was the data-dependent change branch itself. The maskor
form removes it:

```cpp
{ T _old = fv[fi]; fv[fi] = _n;
  uint64_t _t = (uint64_t)(_n != _old);
  f |= (uint8_t)(mask & (0 - _t));
  active_[w] |= (uint8_t)(mask_w & (0 - _t)); ... }
```

The store is now unconditional; activation is masked to zero on no-change.
Class 0 (`uint64_t`), class 1 (`gs_u128`) and `GsimWideT<N>` fields use the
same compare. The default `branch` path is byte-identical (`cmp`) to the
frozen model; the flag is opt-in.

### 2.2 Why it wins

The model has 4,332 field comparisons, 9,305 field->group activation edges and
1,080 field evaluations/cycle. P1's group-entry run-length data did not cover
these field-change branches; they are data-dependent and much less predictable
than group dispatch. The candidate binary has **44,216 -> 34,629 conditional
branches (-21.7%)**, which is the measured mechanism. The unconditional store
is cheap: the field was going to be read anyway and stays in L1/registers.
A/G are unchanged by construction (25,082 ops/cycle; 194.7 checked / 103.7
active groups).

The worker's first 3-round screen reported a 10.4% median with a noisy
baseline (5.95-6.53 s, some `wall/user ~= 1.10` stalls). The clean 5-round
whole-trial-locked A/B and the 3-round gate A/B reproduce **1.114x** with
`wall/user ~= 1.00`, so the result is not a contention artifact.

### 2.3 Cost

| metric | Stage 2 base | maskor | delta |
|---|---:|---:|---:|
| `.text` (build-matrix metric) | 1,410,415 B | 1,406,383 B | -0.29% |
| model source | 8,370,481 B | 8,769,374 B | +4.8% |
| max RSS | 136,348 KiB | 136,396 KiB | +48 KiB |
| compile CPU | 59.0 s | 53.0 s | -10% |
| A / G | 25,082 / 194.7-103.7 | same | 0 |

The source grows because each field keeps the old value and a mask expression,
but the hot settle bodies shrink slightly and GCC schedules them better.

## 3. S4-A: reset slow path (boundary no-go, measurement only)

The EIR exposes reset as a root select `mux(reset, const0, next_value)` on
1,917 of 2,707 regs. P1's active profile says only **215.1 reset-mux ops
execute per cycle = 1.05% of executed A** (425 regs evaluate/cycle), so the
structural bound is already below the 2% gate.

A measurement-only opt-in `--reset-slowpath-measure` moves the check to the end
of commit and emits the value arm on the fast path. It is correct on the full
image and all fixtures, but the isolated wall is on the gate:

| run | base s | candidate s | gain |
|---|---:|---:|---:|
| primary 3-round | 6.1689 | 6.0640 | 1.70% |
| repeat 3-round | 5.8917 | 5.7696 | 2.07% |
| six clean paired rounds, median | | | **1.99%** |

Instrumented prefix A: 23,064.8 -> 22,741.6 (-1.40%). `.text` -2.59%, model
source +2.24%, RSS +76 KiB. **Verdict: NO-GO** by the pre-registered primary
run (<2%); it is a measurement build, not a product feature, and is not
merged. The repeat shows the lever sits exactly on the 2% boundary.

## 4. S4-C: bit-level activation (no-go, 0.146% of A)

The static census found no pairwise-disjoint consumer masks for any state value
wider than 16 bits. The clean cases (`pmpcfgReg_0/1`, `mcountinhibit`) have
**0 changes over the full image**. The 3.55%-of-A naive narrow-edge bound sits
in groups that read 5-147 other state fields.

A full-image instrumentation (`--profile-bitmiss`, default off, default output
byte-identical) confirmed it. Per-cycle group skip accounting:

| metric | full image | 200k prefix |
|---|---:|---:|
| group skip ops/cycle | 29.92 | 29.95 |
| group skip % of A | **0.146%** | **0.146%** |
| group skip entries/cycle | 0.123 | 0.126 |

The top two skipped groups are 89% of all skip ops yet save only 26.7
ops/cycle combined. Edge misses are 78,809 ops/cycle in the non-additive audit
counter, but whole-group skips are 0.146%. **Verdict: NO-GO**, no split
implemented.

## 5. S4-D: op-class cost model (no-go, -0.15%)

Comparing Stage 1 IR op totals with EIR tree instances shows where the 34,118
recomputed instances land:

| class | recomputed | share of F |
|---|---:|---:|
| eq / mux | 14,888 / 12,854 | 21.9% |
| and / slice / not / or | 2,004 / 1,449 / 889 / 880 | 4.1% |
| redor / concat / zext / redand | 253 / 219 / 159 / 155 | 0.6% |
| **add / sub / mul / shift / ordered cmp** | **~324** | **0.26%** |

96.3% of recomputation is cheap `eq`/`mux`/`and`/`slice`; the frozen `cost`
policy already extracts nearly all expensive ops. An opt-in op-class-weighted
policy (`expcost`, default off, `cost` EIR byte-identical) cut A by 1.46%
(25,081.9 -> 24,715.6) but was 0.15% slower (6.1172 vs 6.1043 s); aggressive
budgets were 46-48% slower. **Verdict: NO-GO.** This is another confirmation
that A is not a wall proxy.

## 6. Correctness and reproducibility

All Stage 4 candidates:

- 200k prefix: 80 B sha256
  `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- Full image: 513 B sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  `HIT GOOD TRAP` pc `0x80003aa6`, 1,510,403 cycles, 415,168 instructions.
- EIR fixture suite: 13/13 PASS.
- Default codegen (`branch`) is byte-identical to the frozen model
  (`cmp` on `model.cpp`/`model.h`).
- Gate candidate binary sha256
  `e580c14c8c4971e9f13bcf56a8be8390b8546d816ca6c1809528f1c7580898c4`.

Gate command:

```sh
cd /home/abc/gsim-sv-proto-s4lead
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --out out/stage4/gate/model --dirty-regs --activation=maskor
python3 bench/build_matrix.py --model out/stage4/gate/model \
    --config O3='-O3 -std=c++17' --baseline O3 --cpu 6 --rounds 3 \
    --out-root bench/results/stage4/gate-matrix
```

## 7. Lever ledger

| lever | measured effect | status |
|---|---|---|
| branchless field activation (`maskor`) | **1.114x wall; 1.141x on second image** | **effective, default** |
| maskor group rescan g320 -> g192 | **1.047x full NPC, A -14.1%** | **effective, adopted** |
| commit-path maskor | 0.797x (-20.3%) | **reverted** |
| reset slow path | 1.70-2.07% (median 1.99%), A -1.40% | no-go, measurement-only |
| bit-level activation split | 0.146% of A runtime | no-go |
| op-class inline/extract model | -0.15% wall, A -1.46% | no-go |
| Stage 2 frozen `branch` + g320 | 5.852 s, 2.154x | fallback path |

## 8. Branches / worktrees

| branch | worktree | HEAD | state |
|---|---|---|---|
| `s4b-lead` | `/home/abc/gsim-sv-proto-s4b-lead` | this report | 4b: second image, group rescan, default |
| `s4-lead` | `/home/abc/gsim-sv-proto-s4lead` | `b033698` | Stage 4 program, census, maskor merge, gate |
| `s4-act` | `/home/abc/gsim-sv-proto-s4act` | `79ff2c7` | maskor/hybrid, positive |
| `s4-reset` | `/home/abc/gsim-sv-proto-s4reset` | `211ba4e` | reset measurement, no-go |
| `s4-bits` | `/home/abc/gsim-sv-proto-s4bits` | `9a8d736` | bit-miss instrumentation, no-go |
| `s4-cost` | `/home/abc/gsim-sv-proto-s4cost` | `fa8967b` | expcost, negative |

Stage 1/2/3 branches are untouched. No PRs, no force-pushes.

## 9. Recommendation

- Keep `maskor` as the default (`--activation=branch` remains a fallback) and
  use the g192 group artifact. The final plain `-O3` build is **5.024 s /
  2.54x Verilator / 0.571x GSIM**, 16.3% below Stage 2 on the primary image
  and 19.1% below it on the second image.
- The commit-path maskor extension is a measured -20.3% regression; do not
  retry it without a different activation representation (the branch is only
  ~6% taken and predictable).
- No further single-thread micro-lever in this set moved wall: reset 1.7-2.1%
  (measurement-only), bit-level 0.146% of A, cost model -0.15%. The remaining
  work is MT.
