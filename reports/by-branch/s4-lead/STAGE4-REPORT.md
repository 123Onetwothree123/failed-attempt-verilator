# Stage 4 report: branchless activation breaks the plateau

Date: 2026-12-05. Owner: S4 lead. Base: master `47c82eb` (Stage 3 close;
Stage 2 code freeze `129fcea`). Lead worktree `/home/abc/gsim-sv-proto-s4lead`,
branch `s4-lead`.

Status: **Gate met.** One stage-4 lever is effective: opt-in branchless field
activation (`--activation=maskor`) cuts full-NPC wall by **10.2-11.4%** and
raises the plain `-O3` ratio to **2.397x Verilator**. The other three items
(reset slow path, bit-level activation, op-class cost model) are measured
negative results. The frozen Stage 2 default (`branch`) is byte-identical and
unchanged; `maskor` is an explicit opt-in codegen choice, not a default flip.

## 1. Headline

Same interleaved A/B, isolated core 6, same image, 3 rounds
(`bench/results/stage4/gate-matrix/O3/` and `bench/results/stage4/gate/ab/`).
The host runs faster than at Stage 3; the ratio is the stable number.

| build | wall s | vs Verilator | vs GSIM | cycles | correctness |
|---|---:|---:|---:|---:|---|
| Verilator | 12.602 | 1.00x | 0.224x | 1,510,403 | golden |
| GSIM | 2.819 | 4.47x | 1.00x | 1,510,403 | golden |
| Stage 2 frozen, plain `-O3` | 5.852 | 2.154x | 0.482x | 1,510,403 | golden |
| **Stage 4, plain `-O3` + maskor** | **5.257** | **2.397x** | **0.536x** | 1,510,403 | golden |
| Gate (`>= 5%`, `<= 5.84 s`, `>= 2.24x`) | | **PASS** | | | |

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
| branchless field activation (`maskor`) | **1.114x wall, 2.397x Verilator** | **effective, opt-in** |
| reset slow path | 1.70-2.07% (median 1.99%), A -1.40% | no-go, measurement-only |
| bit-level activation split | 0.146% of A runtime | no-go |
| op-class inline/extract model | -0.15% wall, A -1.46% | no-go |
| Stage 2 frozen `branch` default | 5.852 s, 2.154x | kept byte-identical |

## 8. Branches / worktrees

| branch | worktree | HEAD | state |
|---|---|---|---|
| `s4-lead` | `/home/abc/gsim-sv-proto-s4lead` | this report | program, census, maskor merge, gate |
| `s4-act` | `/home/abc/gsim-sv-proto-s4act` | `79ff2c7` | maskor/hybrid, positive |
| `s4-reset` | `/home/abc/gsim-sv-proto-s4reset` | `211ba4e` | reset measurement, no-go |
| `s4-bits` | `/home/abc/gsim-sv-proto-s4bits` | `9a8d736` | bit-miss instrumentation, no-go |
| `s4-cost` | `/home/abc/gsim-sv-proto-s4cost` | `fa8967b` | expcost, negative |

Stage 1/2/3 branches are untouched. No PRs, no force-pushes.

## 9. Recommendation

- Keep `--activation=maskor` opt-in and the Stage 2 default `branch`
  byte-identical. The gate candidate is plain `-O3` plus this explicit codegen
  choice; the plateau is broken: **2.397x Verilator, 10.2-11.4% over Stage 2**.
- Before flipping the default, measure a second image/workload and check the
  field change-rate distribution: branchless pays when field-change branches
  mispredict; a design with a much higher change rate may pay for the
  unconditional stores.
- Follow-up (separate item): the reg-commit activation in `commit()` is still
  branchy; applying the same maskor form there may add 1-2%.
- Single-thread work is no longer the bottleneck. The next project is MT.
