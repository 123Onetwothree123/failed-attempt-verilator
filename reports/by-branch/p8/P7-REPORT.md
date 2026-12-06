# P7 report: producer-side commit and lazy pre settle

Date: 2026-12-06. Owner: P7 lead. Base: master `7970ffd` (Stage 4b:
`maskor` default + g192). Worktree `/home/abc/gsim-sv-proto-p7`, branch `p7`.
Status: **gate passed, defaults flipped, clang added.** The two levers are
now the codegen defaults (`--no-lazy-pre` / `--no-commit-changed` are the
fallbacks). GCC `-O3` is **1.2122x** over the g192 base (5.0417 -> 4.1616 s,
1.2190x on the second image). clang 23 `-O3` then adds **1.0565x** on the
primary image (4.1242 -> 3.8873 s) and **1.0674x** on the second image. Every
candidate is bit-identical on the 200k prefix, the full NPC image, the 13 EIR
fixtures, and the second image.

## 1. Headline

| build | wall s | vs Verilator | vs g192 base | cycles |
|---|---:|---:|---:|---:|
| Verilator (reference) | 12.602 | 1.00x | 3.44x | 1,510,403 |
| g192 base, GCC (master `7970ffd`) | 5.0417 | 2.500x | 1.00x | 1,510,403 |
| P7 defaults, GCC 16 `-O3` | 4.1616 | 3.028x | 1.2122x | 1,510,403 |
| **P7 defaults, clang 23 `-O3`** | **3.8873** | **3.282x** | **1.2757x direct** | 1,510,403 |

Cumulative A/B: 5 isolated interleaved rounds, every round 1.1972-1.2181x,
`wall/user <= 1.002`, full UART sha `0a299bbf...`, halt PC `0x80003aa6`,
good trap. Second image (`microbench_variant_test4x.bin`, 1,685,195 cycles):
5.8065 -> 4.7554 s, **1.2190x**, 3 rounds 1.2159-1.2300, UART
`9a43e64a...`. 200k prefix sha `1d40202d...` on both. Applying the cumulative
ratio to the Stage 4b 5.024 s reference gives **~4.14 s / 3.04x** (GCC).

The clang 23 result is **3.8873 s / 3.282x Verilator (12.76 s) / 0.738x GSIM
(2.87 s)**. It does **not** meet the pre-registered `< 3.5 s` (>= 3.6x) bar;
the measured compiler gain is 5.65% on P7, not the 9.49% P6 saw on the
pre-P7 model. An independent P6 cross-check on the same default model (core
10, 5 rounds) measured **3.9015 s / 1.0625x (+6.64%)**, so the post-P7 gap is
5.6-6.6% and every round of both images favours clang. P7's producer-side
commit removes the branch-heavy 583-entry commit loop, which is precisely the
code where GCC lost ground; the residual model has a narrower compiler gap
(P6 1.100x pre-P7 -> 1.0565-1.0625x post-P7). The second image confirms the
sign and size (1.0674x), so this is not an overfit.

For the baseline decision, P6 separately measures GCC PGO on this same model
at **2.976 s / 4.29x Verilator**, 23.5% faster than clang plain, but its
profile is trained on the first 200k cycles of the same workload; it is a
backup, not the plain default. clang remains the release plain compiler
(>= 5% over GCC plain on both images).

## 2. P7-C: settle pass distribution and lazy pre settle

g192 has 795 groups, 100 active words, 25 settle chunk functions. A
measurement-only `--pass-profile` counts every phase's word checks, live
words, bit checks, executions and executed static ops, plus per-step
duplicate and step-end live words. 200k prefix, 203,827 steps:

| per step | pre-edge settle | post-edge settle |
|---|---:|---:|
| settle calls | 1.000 | 1.000 |
| word checks (100 words) | 100.000 | 100.000 |
| non-empty words | **0.019** | **31.385** |
| bit checks | 0.155 | 247.558 |
| groups executed | **0.023** | **123.086** |
| static ops executed | 4.0 | **19,319.9** |
| share of executed ops | 0.021% | 99.979% |

Step-end live words are **0.000** and duplicate executions are 0.019/step
(image-load only), so there is no fixed-point loop: one pass per settle
drains, and the pre-edge settle does no work in steady state. Halving the
pass count cannot approach 2x; the only lever is removing the empty pre scan
(100 word checks + 25 chunk calls per step).

`--lazy-pre`: input setters raise a dirty flag; `step()` runs the pre settle
only when it is set. Result 5.0555 -> 4.9570 s, **1.0172x**, every round
1.0135-1.0219, `.text` +183 B. **KEEP.** On the final candidate the
instrumented prefix gives `settles/step = 1.019` (down from 2.000; the pre
settle runs only on the 1.9% of steps with an input change), the post settle
is unchanged, and step-end live words are 0.

## 3. P7-E: producer-side reg change detection (the main win)

`commit()` evaluated 582.8 dirty regs per step and found only **24.1**
changes (4.13%). The generated loop pays a dirty-index load, a
`reg_next_buf` load, a reg load, a compare, a branch and a dirty-array clear
per evaluated reg, plus an activation loop only for the few changes.

`--commit-changed` moves the change test to the producer, where the next
value has just been materialised: the reg assignment computes `_n`, stores
it in `reg_next_buf`, and appends the index to a candidate list only when
`_n != reg`. `commit()` iterates that candidate list and still re-checks
`_n != reg` before applying, so a stale candidate (possible when a reg is
re-evaluated across an input-change step) is a no-op. The `dp` dirty-present
array disappears. Semantics are unchanged; the 583-entry scan happens where
the value is already in a register instead of in a second pass over memory.

Results (isolated, interleaved, core 11):

| comparison | rounds | base s | candidate s | speedup |
|---|---:|---:|---:|---:|
| isolate E (lazy-pre -> +commit-changed) | 4 | 4.9064 | 4.1779 | **1.1732x** |
| cumulative (g192 -> lazy-pre+commit-changed) | 5 | 5.0417 | 4.1616 | **1.2122x** |
| second image, cumulative | 3 | 5.8065 | 4.7554 | **1.2190x** |

Every cumulative round is 1.1972-1.2181x (`wall/user <= 1.002`);
second-image rounds 1.2159-1.2300. `.text` 1,513,386 -> 1,477,337 B
(-2.38%), binary 1,529,656 -> 1,496,888 B, model source 8,971,538 ->
8,978,182 B (+0.07%), max RSS 136,368 -> 136,240 KiB. The final
candidate's instrumented prefix confirms `commit` candidates/step drop
**582.8 -> 24.1** (24.2x), activation entries stay 95.7/step, and the post
settle executes the identical 31.4 live words / 123.1 groups / 19.3k ops.
A full-image user-time check also shows 4.968 -> 4.034 s CPU (-18.8%).
13/13 EIR fixtures pass with lazy-pre + commit-changed. **KEEP.**

## 4. Negative results, with the measured bound

### P7-A event-driven worklist: no-go on the measured maintenance cost
The frozen activation is already batched: the post-edge settle executes
**1,602** `active_[w] |= mask & (0-t)` word ORs plus **168** same-word `f |=`
per step (1,770 activation updates) for 123 executing groups. The whole scan
it would replace is 100 word checks (only 31.4 live). A worklist needs at
least one push (plus dedupe and topological drain ordering) per activation,
i.e. 1,770 operations against 200 before counting the drain. P7-A is a no-go
by the program's own rule (maintenance > scan); no strictly-worse model was
built.

### P7-B cluster coarse skip: no-go on the live-word distribution
Live words are 31.4 of 100. For 8-word clusters the probability a cluster is
live is `1-(0.686)^8 ~ 0.95`, so a cluster summary checks 13 clusters plus
~12x8 words = 109 word checks against 100: no reduction. For 4-word clusters
it is 25 + 19x4 = 101. The check cost is also small: removing the entire
empty pre scan (100 checks + 25 calls) is worth 1.72%, so the whole post
scan is < 1%. No-go.

### P7-D dispatch form: no-go, the conditional chain wins
Dynamic counts: the post settle examines 100 words and 247.6 bits per step
and executes 123.1 bodies; the real `f` distribution has 3.65 set bits per
live word, and `f = 255` is the single most common value (15% of live
words). Prefix screen vs the chain:

| variant | prefix speedup | verdict |
|---|---:|---|
| `--dispatch switch` (ctz + 8-case jump table) | **0.6427x** | no-go (-36%) |
| `--dispatch goto` (computed goto) | 0.9367x | no-go (-6.3%) |

The indirect branch per executed group costs far more than the 124 bit tests
it removes; the all-bits-set word (8 predictable taken branches in the chain)
is the common case, not the exception.

### P7-E chunk size: no-go, the default 4 words/function is best
Prefix screens, base and cumulative candidate:

| variant | speedup (base / cc) | verdict |
|---|---:|---|
| `--settle-chunk 8` (13 functions) | 0.9791 / 0.9831 | no-go |
| `--settle-chunk 16` (7 functions) | - / 1.0040 | noise (<1%) |
| `--settle-chunk 25` (4 functions) | 0.9675 / - | no-go |
| `--settle-chunk 100` (1 function) | 0.9230 / 0.9487 | no-go |

### P7-F hot-group / heat reorder: no-go on the full image
`--group-heat` uses the pass-profile execution counts and a Kahn
topological reorder that places hot ready groups first; the fit is from the
200k prefix of the primary image. Prefix +2.69%, but it does not survive the
full image:

| run | rounds | base s | heat s | speedup |
|---|---:|---:|---:|---:|
| full primary, first screen | 3 | 4.1775 | 4.1506 | 1.0109x |
| **full primary, confirmation** | **5** | **4.1780** | **4.1766** | **1.0003x** |
| second image (unseen, same heat) | 3 | 4.8189 | 4.7818 | 1.0072x |

`.text` +4,288 B. The prefix gain is a code-placement artifact of the hot
first 200k cycles and does not hold over the full image; **NO-GO**, not
merged.

## 5. Lever ledger

| lever | measured effect | status |
|---|---|---|
| **P7-E producer-side commit (`--commit-changed`)** | **1.1732x isolated, 1.2122x cumulative, 1.2190x image 2** | **KEEP** |
| **P7-C lazy pre settle (`--lazy-pre`)** | **1.0172x** | **KEEP** |
| P7-A event worklist | 1,770 maintenance ops vs 200 scan checks | no-go (rule) |
| P7-B cluster skip | 95% of 8-word clusters live; 109 vs 100 checks | no-go |
| P7-D switch / goto dispatch | 0.6427 / 0.9367 prefix | no-go |
| P7-E chunk 8/16/25/100 | 0.98 / 1.004 / 0.97 / 0.92 prefix | no-go |
| P7-F heat reorder | 1.0003x full, 1.0072x image 2 | no-go |

## 5b. Fusion-parameter recalibration under P7/maskor/clang

The EIR builder's fusion parameters were chosen before P7/maskor/clang. The
EIR was rebuilt from the frozen Stage 1 IR
(`/home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json`) for every point, then
re-grouped with the product settings (cap 35 nodes / 192 ops), emitted with
the P7 defaults, and built with clang 23 `-O3`. The default point reproduces
the frozen EIR (`6da3283d...`) and groups (`2b112c92...`) byte-for-byte, and
every variant's 200k prefix UART matches the golden.

Screen: 200k prefix, 3 interleaved rounds against the current default
(clang + P7, 0.5486 s prefix), isolated core 11, `wall/user < 1.15`.

| variant | max-expr | budget | fanout | M | F | fields | groups | `.text` B | A ops/cyc | exec/cyc | prefix |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **default** | **64** | **6** | **8** | 9,324 | 126,536 | 5,201 | 795 | 1,017,687 | 19,319.9 | 123.09 | 1.0000 |
| m32 | 32 | 6 | 8 | 9,686 | 126,468 | 5,269 | 801 | 1,017,111 | 19,197.7 | 122.16 | 0.9675 |
| m128 | 128 | 6 | 8 | 9,172 | 126,532 | 5,282 | 796 | 1,014,231 | 19,524.7 | 126.24 | 0.9815 |
| m256 | 256 | 6 | 8 | 9,093 | 126,532 | 5,237 | 786 | 1,014,263 | 19,415.1 | 121.33 | 0.9970 |
| b4f8 | 64 | 4 | 8 | 13,772 | 98,775 | 5,215 | 655 | 985,527 | 16,615.9 | 112.30 | 0.9976 |
| b8f8 | 64 | 8 | 8 | 9,196 | 127,952 | 5,137 | 803 | 1,030,135 | 19,850.9 | 124.79 | 0.9868 |
| b6f4 | 64 | 6 | 4 | 9,738 | 124,026 | 5,613 | 788 | 1,039,671 | 18,401.8 | 119.58 | 0.9784 |
| b4f4 | 64 | 4 | 4 | 13,902 | 98,092 | 5,337 | 650 | 987,911 | 16,523.8 | 110.62 | **1.0011** |
| b8f4 | 64 | 8 | 4 | 9,658 | 124,926 | 5,570 | 791 | 1,048,919 | 18,702.2 | 121.24 | 0.9503 |

**No candidate reaches the 1% prefix bar** (best: budget 4 / fanout 4 at
+0.11%, inside noise), so none was promoted to a full-NPC A/B. Conclusion:
**the fusion policy is unchanged after P7**; keep `max-expr-ops = 64`,
`cost_budget = 6`, `cost_max_fanout = 8`.

The sweep also sharpens two points:

- Extracting more (budget 4) cuts executed work **14.5%** (19,320 -> 16,524
  A), fields +0.3%, `.text` -2.9%, but wall is flat. This is the strongest
  A-is-not-wall-proxy datapoint in the project: the saved activations are
  paid back in field compares/activation entries.
- Tree size is already at its optimum: smaller trees (32) add M/fields/groups
  and lose 3.3%; larger trees (128/256) save a few nodes but increase fields
  and executed groups and lose 1.9% / 0.3%. Fanout 4 alone loses 2.2%; it
  only ties when combined with budget-4 extraction.

## 5c. Chunk-local field caching (last single-thread lever)

Implementation (measurement-only, default off): `--field-cache word|chunk`
with `--field-cache-max N` and `--field-cache-subset all|live`. For each
scope the class-0 fields read or written by its groups are hoisted into
`uint64_t v64_i` locals, all body reads/writes use the locals, and the
epilogue writes back only when the member differs. Word prologues are inside
`if (active_[w])`; a scope whose field set exceeds `N` is skipped. Activation
bits, change detection (`_t`) and the commit candidate list are untouched.
With the flags off the default source is still byte-identical
(`da14bec0...`).

Field-set census (class-0 fields, g192; "live" = written and read in the
same scope):

| scope | all min/median/max | live median | <=24 | <=48 | <=96 | <=192 | <=256 |
|---|---:|---:|---:|---:|---:|---:|---:|
| group (1 group) | 0 / 22 / 143 | 2 | 502/795 | 765 | 787 | 795 | 795 |
| word (8 groups) | 22 / 135 / 318 | 24 | 1/100 | 2 | 19 | 96 | 98 |
| chunk (32 groups) | **212 / 443 / 600** | 149 | 0/25 | 0 | 0 | 0 | 2 |

Wall screen (200k prefix, 3 interleaved rounds, clang + P7, isolated):

| variant | scope / max | prefix | `.text` B | model B | compile CPU s | RSS KiB | full run CPU s |
|---|---|---:|---:|---:|---:|---:|---:|
| default | off | 1.0000 | 1,017,687 | 8,978,182 | 13.32 | 135,876 | 3.86 |
| ch256 | chunk / 256 | 0.9207 | 1,052,711 | 8,997,117 | 13.50 | 135,836 | 4.21 |
| ch512 | chunk / 512 | 0.5247 | 1,275,079 | 9,248,239 | 14.53 | 136,080 | 7.43 |
| w24 | word / 24 | 0.9975 | 1,016,279 | 8,976,451 | 13.41 | 136,028 | 3.87 |
| w48 | word / 48 | **1.0008** | 1,016,279 | 8,977,122 | 13.24 | 136,028 | 3.87 |
| w96 | word / 96 | 0.9295 | 1,020,967 | 9,020,131 | 13.26 | 135,892 | 4.12 |
| w192 | word / 192 | 0.6606 | 1,310,983 | 9,510,786 | 13.39 | 136,116 | 6.02 |
| w24l | word / 24 live | 0.9520 | 1,043,351 | 9,017,619 | 13.65 | 135,872 | 4.05 |
| w48l | word / 48 live | 0.8887 | 1,093,575 | 9,087,914 | 14.01 | 135,904 | 4.34 |
| w96l | word / 96 live | 0.8050 | 1,173,255 | 9,181,735 | 14.03 | 136,240 | 4.92 |

`compile CPU` is clang `-O3` user+sys for the model, `full run CPU` is the
full-image user+sys of the cached model; every build used in the screen
passes the 200k golden. The first chunk-512 attempt exposed a codegen bug
(cache state leaked into the port getters); the fix clears the map after
each chunk, and the reported ch512 numbers use the fixed build.

**No candidate reaches +1%** (best: word/48 at +0.08%, noise), so none went
to a full-NPC A/B. Chunk-local caching is structurally impossible at this
granularity: no chunk has <= 192 class-0 fields (min 212, median 443); the
two <= 256 chunks lose 8%, and forcing 512 loses 47% to register spills.
Word-scope caching with a small set (1-2 cached words) is indistinguishable
from the default, and larger sets lose monotonically. The live-only subset
is worse still because the prologue/writeback is paid even when the producer
or consumer group does not execute.

Conclusion: **clang already performs the profitable short-range field
forwarding**; explicit chunk-local caching only adds prologue loads, locals
and register pressure. No change is adopted. **Single-thread freezes here**
at clang + P7 defaults: 3.8873 s / 3.282x Verilator / 0.738x GSIM.

## 6. Reproduce

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 192 --out out/p7/g192/cc \
    --dirty-regs --activation=maskor --lazy-pre --commit-changed
g++ -O3 -std=c++17 -I out/p7/g192/cc out/p7/g192/cc/model.cpp \
    bench/npc_main.cpp -o out/p7/g192/cc/build/npc
```

`--lazy-pre` and `--commit-changed` are now the defaults;
`--no-lazy-pre` and `--no-commit-changed` restore the previous codegen
byte-for-byte. With both fallbacks the g192 source is byte-identical to the
pre-P7 model (`/tmp/opencode/p7_off/model.cpp` cmp with
`out/p7/g192/base/model.cpp`). The measurement-only flags (`--pass-profile`,
`--dispatch`, `--group-heat`) do not affect the default.

clang build:

```sh
clang++ -O3 -std=c++17 -I out/p7/g192/def out/p7/g192/def/model.cpp \
    bench/npc_main.cpp -o out/p7/g192/def/clang/npc
```

clang `.text` is 1,071,733 B vs GCC 1,477,337 B (-27.5%); binary 1,086,992 B
vs 1,496,888 B.

## 7. Correctness and artifacts

- 200k prefix: 80 B sha `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- Full NPC: 513 B sha `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  `HIT GOOD TRAP` pc `0x80003aa6`, 1,510,403 cycles, 415,168 instructions.
- Second image: 310 B sha `9a43e64a78ab23ee6c36f93ca4fda679839021f64434787149e801ecf4f47643`,
  1,685,195 cycles.
- Fixtures: 13/13 PASS with `--dirty-regs --cse-max-ops 0` (new defaults)
  and 13/13 PASS with the old explicit flags; `bench/results/p7/
  fixtures-defaults.txt`, `fixtures-cc.txt`. The `--no-*` fallback generates
  a byte-identical pre-P7 model.
- clang A/B: `bench/results/p7/ab-clang-primary-confirm/` (5 rounds,
  1.0511-1.0659x), `ab-clang-variant/` (3 rounds, 1.0594-1.0700x), and the
  direct cumulative `ab-clang-cumulative/` (3 rounds, 1.2688-1.2804x,
  4.9908 -> 3.9123 s).
- Raw A/B: `bench/results/p7/ab-g192-cumulative/`, `ab-g192-cc/`,
  `ab-g192-variant/`, `ab-g192-heat-confirm/`, `pfx-cc*/`.
- Pass profile: `bench/results/p7/g192/pp_prefix.err` (base) and
  `ccpp_prefix.err` (final candidate); parser `bench/p7_analyze.py`.

### Measurement limitation
This host has no usable PMU: there is no `perf` binary and
`perf_event_open(2)` is denied (`/proc/sys/kernel/perf_event_paranoid = 2`),
so branch-miss and cache-miss counters are not available. The report uses
exact dynamic check/execution counts from `--pass-profile`, isolated wall
with `wall/user` validation, full-image user CPU, `.text`, model source and
max RSS as the cache-footprint proxies.
