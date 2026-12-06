# P12 report: execution-layer spike (mux laziness / LUT / SWAR)

Date: 2026-12-06. Owner: P12 lead. Base: master `3a1f501` (P7 frozen model:
g192, maskor, lazy-pre, commit-changed). Worktree
`/home/abc/gsim-sv-proto-p12`, branch `p12`.

Status: **negative on all three paths.** The execution layer is ~13% of step
time and at most 18.6% of its ops are wasted, so the whole ceiling is ~2.3%
wall. The one implementable slice (D2-A) measures +1.1% on the 200k prefix and
0% on the full image. D1-B is 0.35% static, D1-C is structurally unsupported.

## 0. Method

- Frozen inputs: `npc.eir.json` sha `6da3283d...`, g192 groups sha
  `2b112c92...`; 795 groups, 9,318 nodes, 126,536 tree ops, 5,201 fields.
- A (dynamic ops/step) on the 200k prefix, profile build:
  `ops_evaluated = 3,938,747,394 / 200,000 =` **19,693.7 ops/step**
  (the briefing's 19.3k).
- Static census: `bench/p12_census.py` (read-only, 1.2 s).
- Dynamic mux/node counts: new opt-in `--measure-mux` (default off, default
  output byte-identical to the frozen generator; `cmp` on `model.cpp` and
  `model.h` passes). Counters are emitted inside each mux arm, so
  `then + else == exec` is a direct check for arm speculation. The 200k run
  reproduces the golden prefix UART `1d40202d...`.
- All builds `-j2` under `build.lock`; timing under `bench.lock`, core 22,
  alternating A/B order (`bench/p12_ab.py`), discard `wall/user >= 1.15`.
  Control `ref` vs `ref`: 10 rounds, median 1.0035 — the noise floor.

## 1. D1-A: mux arm waste

### 1.1 Shape

The generator inlines both arms into a C++ ternary
(`((cond) ? (then) : (els))` in `gen/eir/codegen.py`, `mux` branch). Only materialized
nodes that are read exclusively from mux arms are evaluated eagerly.

| static metric | value |
|---|---:|
| mux ops / tree ops | 39,318 / 126,536 = 31.1% |
| arm is const / node / op | 36,271 / 12,090 / 30,275 |
| emitted mux sites | 39,575 |

### 1.2 Dynamic (200k prefix)

| metric | value |
|---|---:|
| executed mux sites | 34,035 |
| mux executions | 526,411,242 (2,632 /step) |
| then : else selected | 40.4% : 59.6% |
| arms evaluated per exec | **1.000, at all 34,035 sites** |

**Unselected-arm waste = 0.** No arm is ever evaluated and discarded; if all
arms were materialized the op count would rise by up to 13.5k ops/step
(≈69% of A, crude upper bound). Laziness is already doing that work.

The real waste is eager materialized nodes whose every read is inside a mux
arm:

| arm-only nodes | nodes | waste ops/step | % of A |
|---|---:|---:|---:|
| single-use, same group | 84 | 1,278 | **6.49%** |
| single-use, cross group | 130 | 298 | 1.51% |
| multi-use, same group | 261 | 780 | 3.96% |
| multi-use, cross group | 702 | 1,306 | 6.63% |
| **total** | **1,177** | **3,661** | **18.59%** |

The `single-use, same-group` row is exactly the set the existing inliner can
take without an activation change (refcount 1, no external consumer). It is
above the 5% gate, so D2-A ran (section 2). The other 12.1% needs either
expression duplication (multi-use) or activation rework (cross-group), and is
bounded at ~1.5% wall.

## 2. D2-A: lazy mux arm prototype

`--lazy-arm-max-ops N` (default 0 = off): a `comb` node that is (a) read only
inside mux arms, (b) single-consumer, (c) not a field, and (d) not a top
driver is inlined into its `?:` when its expanded size is ≤ N. This is the
existing inlining path with the 24-op cap lifted; no activation change.
At `N=24` output is byte-identical to the frozen generator.

| variant | inlined nodes | `.text` B | model.cpp B |
|---|---:|---:|---:|
| ref | 42 | 1,040,567 | 9,193,194 |
| la64 | 45 | 1,040,343 | — |
| la128 | 116 | 1,039,079 | 9,190,154 |
| **la256** | **125** (83 new) | **1,038,631** | 9,189,739 |

The 83 new inlines are the 6.49%-of-A set. Correctness: 200k prefix UART
`1d40202d...` and full NPC UART `0a299bbf...` (good trap, 1,510,403 cycles),
bit-identical in every round.

| screen | rounds | median speedup | mean | rounds >1.0 |
|---|---:|---:|---:|---:|
| 200k prefix, ref vs la256 | 23 | **1.0111** | 1.0081 | 18/23 |
| 200k prefix, control ref vs ref | 10 | 1.0035 | 1.0019 | 6/10 |
| full NPC, ref vs la256 | 5 | **0.9958** | 0.9980 | 2/5 |
| 200k prefix, `-flto` (shipped config) | 7 | 1.0045 | — | 5/7 |
| full NPC, `-flto` | 11 | **0.9989** | 1.0001 | 5/11 |

One 5-round full-`-flto` window showed +1.9%, but it did not reproduce: the
11-round alternating run is flat (0.9989) and the baseline drift in the short
window explains it. The prefix gain is real (~+1%) and the full image is not
moved by it.

la128 (the 9-node subset without the big nodes) is *slower*: 0.9897 over 5
rounds. The gain comes from skipping large, rarely-selected nodes (many are
never selected in this image, e.g. 16 nodes with 94 ops at 51k evals/step and
zero reads), matching the per-op cost model: 6.49% of A × ~13% op share ≈
0.8% wall. The full image has a different phase mix and shows no gain.

Gate: +1% prefix is enough to run the full image, but not enough (needs ≥5%)
to justify a per-node v2. **Not shipped**; the knob stays default-off as an
artifact of this spike.

## 3. D1-B: support sets (D2-B skipped)

For every materialized node, the transitive set of state/input leaves:

| support | ≤1 | ≤2 | ≤4 | ≤6 | ≤8 | >8 |
|---|---:|---:|---:|---:|---:|---:|
| nodes by distinct leaves | 508 | 790 | 5,204 | 5,282 | 5,343 | 1,258 |
| nodes by distinct **bits** | 3 | 38 | 136 | 194 | 211 | 6,390 |

Only 194 nodes / 444 static ops (**0.35%**) are 1-bit functions of ≤6 bit
inputs, i.e. a 64-entry LUT. The leaf-count distribution is misleading: most
cones read few fields but those fields are 32/64 bits wide (`eq` on a 32-bit
pair is 64 input bits). Per group, the mean external support is 29.1 distinct
leaves and 218/795 groups exceed 32. A k=6 LUT is not reachable.
→ D1-B <5%, D2-B not built.

## 4. D1-C: narrow packing (D2-C skipped)

| static metric | value |
|---|---:|
| 1-bit ops | 54,704 (43.2% of tree ops) |
| 2-8 bit ops | 47,289 (37.4%) |
| 1-bit ops with all-1-bit operands | 10,841 (8.6%) |
| 1-bit op mix | eq 27,748 + slice 14,691 = 42,439 (78%); bitwise 12,265 |
| best independent 1-bit antichain in one group | 96 (39 groups ≥64) |
| best independent 2-8 bit antichain | 63 (506 groups ≥8) |

Independence is not the blocker — 78% of the 1-bit ops are comparisons/slices
whose operands are 32/64-bit and therefore unpackable, and the remainder are
separate 64-bit fields, not lanes of one word. Packing N narrow ops costs ≥2
shift/mask ops per op for gather/scatter, while a 1-bit op is already 1
instruction; the only way out is changing field storage to packed lanes, and
P8-D measured all-narrow layout at **-20.4%**. → structurally unsupported at
the execution layer without a layout change; D2-C not built.

## 5. Verdict

1. **Execution-layer optimizations have no meaningful space.** Op evaluation
   is ~13% of step time (P10: `c_op` 0.0167 ns × 19.7k = 0.33 µs of a ~2.6 µs
   step). The total wasted-op pool is 18.6% of A → **≤2.3% wall** even with a
   perfect per-node lazy model.
2. D1-A: arms are already lazy (0% double evaluation). The only low-risk
   subset (single-use, same-group arm-only nodes) is 6.49% of A and measures
   **+1.1% prefix / 0% full**. Cross-group (1.5%) and multi-use (10.6%) need
   activation rework or duplication for at most ~1.5% wall.
3. D1-B: 0.35% of static ops in ≤6-bit cones — dead.
4. D1-C: independence exists but operand layout does not; requires the layout
   change already measured negative.
5. **Recommendation: do not build a per-node v2.** If any of this is revived,
   D2-A (raise the inline cap for single-use arm-only nodes) is the only cheap
   one; it is correctness-safe and `.text`-neutral, but it does not move the
   full image.

## 6. Artifacts and reproduction

Code (branch `p12`):
- `gen/eir/codegen.py`: `--measure-mux --measure-nodes FILE` (dynamic census,
  default off) and `--lazy-arm-max-ops N` (D2-A, default 0). Default output is
  byte-identical to `3a1f501`.
- `bench/p12_census.py`: D1-A/B/C static census.
- `bench/p12_ab.py`: alternating-order isolated A/B (p8_ab with order swap).

```sh
python3 bench/p12_census.py
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 192 --measure-mux \
    --measure-nodes bench/results/p12/arm_only.json --out out/p12/mux
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 192 \
    --lazy-arm-max-ops 256 --out out/p12/la256
python3 bench/p12_ab.py --baseline out/p12/ref/npc \
    --candidate out/p12/la256/npc --rounds 15 --cpu 22 \
    --cycles 200000 --out bench/results/p12/ab
```

Raw data: `bench/results/p12/census.json`, `arm_only.json`,
`mux_200k.txt` (40,564 counter lines), `ab-*/ab.json`, `full-la256/`,
`ctl-ref-ref/`. Models and binaries under `out/p12/` (not committed).

## 7. Resources and compliance

- Cores 22 (timing) / 21 (build) throughout; no P10/P11 core touched.
- `free -g` available ≥11 GB; all artifacts on `/home`.
- Builds under `flock build.lock`; timing under `flock bench.lock`; all A/B
  rounds `wall/user <= 1.004`.
- No Verilator/upstream change, no PR; generated code has no logic comments;
  every new codegen knob defaults off and is byte-compared.
