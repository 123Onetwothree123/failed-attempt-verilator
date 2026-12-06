# P7 report: producer-side commit and lazy pre settle

Date: 2026-12-06. Owner: P7 lead. Base: master `7970ffd` (Stage 4b:
`maskor` default + g192). Worktree `/home/abc/gsim-sv-proto-p7`, branch `p7`.
Status: **gate passed.** Two levers are kept; cumulative plain `-O3` is
**1.2122x** over the g192 base (5.0417 s -> 4.1616 s) and **1.2190x** on the
second image. Every kept candidate is bit-identical on the 200k prefix, the
full NPC image, the 13 EIR fixtures, and the second image.

## 1. Headline

| build | wall s | vs Verilator | vs g192 base | cycles |
|---|---:|---:|---:|---:|
| Verilator (reference) | 12.602 | 1.00x | 3.44x | 1,510,403 |
| g192 base (master `7970ffd`) | 5.0417 | 2.500x | 1.00x | 1,510,403 |
| **P7 (lazy-pre + commit-changed)** | **4.1616** | **3.028x** | **1.2122x** | 1,510,403 |

Cumulative A/B: 5 isolated interleaved rounds, every round 1.1972-1.2181x,
`wall/user <= 1.002`, full UART sha `0a299bbf...`, halt PC `0x80003aa6`,
good trap. Second image (`microbench_variant_test4x.bin`, 1,685,195 cycles):
5.8065 -> 4.7554 s, **1.2190x**, 3 rounds 1.2159-1.2300, UART
`9a43e64a...`. 200k prefix sha `1d40202d...` on both. Applying the cumulative
ratio to the Stage 4b 5.024 s reference gives **~4.14 s / 3.04x**.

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

## 6. Reproduce

```sh
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g192.json --cap 192 --out out/p7/g192/cc \
    --dirty-regs --activation=maskor --lazy-pre --commit-changed
g++ -O3 -std=c++17 -I out/p7/g192/cc out/p7/g192/cc/model.cpp \
    bench/npc_main.cpp -o out/p7/g192/cc/build/npc
```

`--lazy-pre` and `--commit-changed` are opt-in flags; with both off the
default codegen is byte-identical to master (`model.cpp` sha
`fe2bcd7c...` for g320, and the g192 source matches master's model). The
measurement-only flags (`--pass-profile`, `--dispatch`, `--group-heat`) do
not affect the default.

## 7. Correctness and artifacts

- 200k prefix: 80 B sha `1d40202d1791457795e3ffd1ff5e82b6b098ff2a4866deb779746780a0d6f274`.
- Full NPC: 513 B sha `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  `HIT GOOD TRAP` pc `0x80003aa6`, 1,510,403 cycles, 415,168 instructions.
- Second image: 310 B sha `9a43e64a78ab23ee6c36f93ca4fda679839021f64434787149e801ecf4f47643`,
  1,685,195 cycles.
- Fixtures: 13/13 PASS with `--dirty-regs --cse-max-ops 0 --lazy-pre
  --commit-changed`; `bench/results/p7/fixtures-cc.txt`.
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
