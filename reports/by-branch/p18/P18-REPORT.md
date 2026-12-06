# P18 report: per-step fixed-cost decomposition

Date: 2026-12-06. Owner: P18. Branch `p18`, worktree
`/home/abc/gsim-sv-proto-p18`, base `3a1f501` (frozen P7/P8 model,
`model.cpp` sha `da14bec0...`, g192: 795 groups, 5,201 fields, 100 active
words, 25 `settle_cN`). No product source change.

## 0. Headline

- The host VM exposes **no hardware PMU**: `perf stat` reports "No supported
  events found" and `APERF`/`MPERF` read as 0. P18-A therefore uses wall/TSC
  cycles, cachegrind instruction/cache/branch simulation, and a measured
  cost model over 11 build/codegen configurations (R^2 = 0.987).
- The premise "op evaluation is only 13% of a step" is a misreading of the
  P10 `c_op` **marginal** regression coefficient, not a time share. The
  generated model retires **27,244 instructions/step**, of which expression
  lines (the op evaluation itself) are **57.4%**. An op share of 13% would
  require ~17 IR ops per core cycle; the measured peak issue rate is ~5-6
  IPC, so it cannot be true.
- The step is **issue- and fetch-bound, not bookkeeping-bound**. Per-step
  time is well predicted by
  `TSC cycles = 0.113*Ir + 2.73*L1i_misses + 3.51*branch_mispredicts`
  (TSC cycles, RMSE 75 cycles / 0.8%).
- The only measured lever above 5% is **code layout**. BOLT on this exact
  model source is **1.245x full image / 1.250x prefix** (4.083 -> 3.279 s in
  the paired run; 3.83 -> ~3.06 s normalized), and it works by cutting L1i
  misses 25% (2,278 -> 1,713/step). This reproduces P11's 1.27x independently.
- Structural items are all small and/or negative when ablated: chunk merge
  +0.1%, activity width bound <2%, heat reorder -3.1%, commit already
  optimized (direct scan -11.5%), activation batching +1.1% (P8-B).
  **Verdict: the fixed cost is structural (instruction issue of a large
  scattered op stream); ship the layout/compiler lever, do not change
  codegen.**

## 1. P18-A: counters

### 1.1 What the host can measure

`sudo perf stat -e cycles,instructions ...` fails with "No supported
events found. The cycles event is not supported." Software events work
(`task-clock`, `page-faults`, `context-switches`); `msr/tsc/` is listed but
returns no count, and `rdmsr 0xE7/0xE8` (APERF/MPERF) returns 0. `perf
record -e cpu-clock` works for IP sampling only (no branch stack); we used
it for the top-symbol cross-check in 1.3.

Substitutes, all measured on the same core (`taskset -c 12`, `flock
bench.lock`):

| quantity | method |
|---|---|
| cycles | `rdtscp` in-process; TSC 3.0720 GHz (0.30 s calibration) |
| core clock | dependent 1-cycle add chain: 0.596 TSC/iter => core/TSC 1.677 (~5.15 GHz) |
| instructions | cachegrind `Ir` (exact, deterministic) |
| L1i/L1d/LL | cachegrind simulation (64K/16-way I1, 48K/12-way D1, 36M LL) |
| branches/mispredicts | cachegrind branch simulation |
| function attribution | `rdtscp` per `settle_cN` + cachegrind per function |

### 1.2 Per-step numbers (full NPC, steady state)

| metric | per step (full / 200k prefix) |
|---|---:|
| TSC cycles (native, no probe) | 7,790 / 8,520 |
| estimated core cycles @5.15 GHz | 13,060 / 14,290 |
| instructions retired | 27,244 |
| branches | 2,133 |
| branch mispredicts (11.0%) | 234 |
| L1i misses (9.4-9.7% of refs) | 2,642 |
| L1i lines fetched (64 B) | 169 KB/step |
| LLi misses (DRAM code) | 0.16 |
| D1 misses | 153 |
| LLd misses (steady state) | ~0 |
| IPC (TSC cycles) | 3.2 |
| IPC (estimated core cycles) | 1.9 |

IPC is quoted against TSC cycles because the core clock is only inferred;
against core cycles the machine retires ~1.9 instructions/cycle, i.e. it is
stalling roughly two thirds of the time. 169 KB of code fetched per step
against a 48 KB L1i explains why.

### 1.3 Top symbols (100k-cycle cachegrind run, share of total)

| function | Ir | L1i misses | mispredicts |
|---|---:|---:|---:|
| settle_c0 | 16.5% | 14.3% | 10.0% |
| settle_c4 | 10.8% | 10.6% | 6.4% |
| settle_c2 | 9.0% | 9.8% | 10.7% (59% of all indirect) |
| settle_c20 | 8.9% | 9.5% | 11.3% |
| settle_c21 | 8.3% | 11.6% | 13.8% |
| settle_c6 | 7.5% | 6.0% | 1.6% |
| settle_c24 | 4.7% | 7.6% | 10.4% |
| commit | 4.1% | 0.5% | 13.1% |
| settle_c1 | 4.0% | 4.4% | 5.1% |

`commit` is instruction-light but data-miss heavy (12% of D1 read misses)
and mispredict heavy (13%); its measured time share is 3.2%. The `settle_c*`
bodies dominate everywhere; the top 7 chunks are 65% of instructions and 70%
of L1i misses.

The per-chunk TSC probe shows why layout matters: c0 12.1%, c21 9.0%, c2
8.7%, c4 8.6%, c20 7.0%, c6 6.1%, c24 5.7%, and the other 18 chunks
0.8-4.2% each. All 25 chunk functions are called every step; 31.4 of 100
words are live and spread over the 1 MB of text, so a step executes bodies
in ~20 of the 25 chunks and touches ~160 KB (16%) of code scattered across
the whole section. (Probe overhead is ~10% and is included in these shares;
it is uniform across chunks.)

An independent `perf record -e cpu-clock -F 20000` on the 200k prefix (11K
IP samples; hardware events are unavailable) gives time shares c0 12.4%,
c21 9.6%, c2 9.5%, c4 9.1%, c20 8.4%, c24 6.2%, c6 5.6%, c22 4.1%,
c1 3.9%, c23 3.1%, **commit 3.08%**. The commit number matches the TSC
probe (3.21%) and the cachegrind instruction share of the chunks matches the
sample shares within ~1 point, so the cachegrind attribution below is
consistent with real sampling.

## 2. P18-B: counts and per-item attribution

Counters from a measurement-only transform of `model.cpp`
(`bench/p18_probe.py`: TSC around each phase/chunk, dynamic counters) and
from the 200k `--pass-profile` run:

| per step | count |
|---|---:|
| settle calls | 1.005 |
| activity word checks | 100.5 |
| non-empty activity words | 31.4 |
| group bit tests | 247.6 |
| groups executed | 123.1 |
| field compares | 872 |
| field changes | 144 |
| 64-bit field stores | 865 |
| activation word ORs | 1,794 |
| commit candidates | 24.1 |
| commit activation entries | 95.7 |
| phase split (pre/commit/post) | 0.10% / 3.21% / 95.67% |

Instruction attribution by generated construct (cachegrind line data, same
30k-step window as the configuration table below; `bench/p18_annotate.py`):

| item | Ir/step | Ir % | L1i % | mispred % |
|---|---:|---:|---:|---:|
| expression / op evaluation | 13,155 | 56.6 | 57.6 | 38.5 |
| activation word OR (`active_[w] |= mask`) | 3,295 | 14.2 | 9.4 | 0.0 |
| reg compare + candidate append | 1,272 | 5.5 | 3.9 | 21.7 |
| other generated / helpers | 1,267 | 5.4 | 4.2 | 2.1 |
| field compare | 564 | 2.4 | 1.9 | 0.0 |
| field store | 652 | 2.8 | 3.1 | 0.0 |
| reg next store | 519 | 2.2 | 2.6 | 0.0 |
| group bit test (`if (f & bit)`) | 434 | 1.9 | 4.2 | 20.3 |
| commit (cmp/act/load) | 426 | 1.8 | 0.0 | 11.6 |
| word check (`if (active_[w])`) | 338 | 1.5 | 3.0 | 5.6 |
| prologue/epilogue (line 0) | 1,300 | 5.6 | 10.0 | 0.1 |
| **total** | **23,249** | 100 | 100 | 100 |

(The 100k-step window gives expression lines 57.4% / activation 14.3% and the
same shares within one point; its absolute rate is 27,088 Ir/step because
the later cycles execute more groups.)

### 2.1 Measured cost model

Eleven configurations (compiler and layout variants of the identical EIR)
were timed round-robin on the 200k prefix and simulated with cachegrind:

| config | Ir/step | L1i/step | Bcm/step | wall s |
|---|---:|---:|---:|---:|
| base | 23,611 | 2,278 | 215 | 0.5653 |
| o2 | 23,985 | 2,212 | 216 | 0.5622 |
| ch2 | 23,836 | 2,280 | 213 | 0.5647 |
| ch8 | 23,390 | 2,286 | 212 | 0.5656 |
| ch25 | 23,954 | 2,350 | 217 | 0.5758 |
| heat | 24,328 | 2,336 | 211 | 0.5837 |
| os | 26,069 | 2,213 | 228 | 0.5817 |
| oz | 29,325 | 2,220 | 230 | 0.5936 |
| ch100 | 25,221 | 2,492 | 218 | 0.6093 |
| direct commit | 30,477 | 2,373 | 218 | 0.6385 |
| **BOLT** | **23,085** | **1,713** | **202** | **0.4524** |

Ordinary least squares on per-step TSC cycles:

```
cycles = 0.1132 * Ir + 2.732 * L1i_misses + 3.510 * Bcm - 1137
RMSE 75 cycles (0.8%), R^2 = 0.987
```

The negative intercept is the usual collinearity offset between Ir and L1i
misses; interpret the coefficients as marginal costs. The L1i coefficient is
independently bounded by the BOLT delta: -565 L1i misses/step and -0.113
s/200k (~-1,560 TSC cycles/step) imply 2.6-2.8 TSC cycles per avoided miss.
The instruction coefficient is bounded by the `-Os/-Oz/direct` deltas to
0.09-0.15 TSC cycles per instruction (peak IPC 6.5-11 for this ALU-dense
code), against an average IPC of ~3 in the real mix.

Because the fit describes *differences between configurations* to 0.8%, not a
clean absolute partition, the absolute layout share uses the BOLT delta:
-565 L1i misses/step and -0.113 s/200k against the full-image base of 7,790
TSC cycles/step (the 200k prefix reads 8,520 because the one-time 136 MB
model/RAM allocation is amortized over fewer steps) means **~20% of the step
is layout/fetch waste**, with ~92% of the BOLT saving coming from fewer L1i
misses and only ~4% from fewer instructions. The remaining ~80% is
instruction issue plus data/branch stalls, allocated by instruction share
with a surcharge for the mispredict-heavy items:

| item | Ir % | L1i % | mispred % | estimated time share |
|---|---:|---:|---:|---:|
| op expressions | 56.6 | 57.6 | 38.5 | ~55% |
| activation OR | 14.2 | 9.4 | 0.0 | ~8% (measured batching: ~3% total) |
| reg compare + append | 7.7 | 6.5 | 21.7 | ~9% |
| field compare + store | 5.2 | 5.0 | 0.0 | ~5% |
| word + group scan | 3.4 | 7.2 | 25.9 | ~6% |
| commit | 1.8 | 0.0 | 11.6 | 3.2% (measured by TSC) |
| other / prologue | 11.0 | 14.2 | 2.2 | ~11% |

Estimated shares carry about +-5 points; the ordering is well determined by
the exact Ir and event counts. Validation from the ablations: commit is
measured directly at 3.2% (the direct-scan fallback costs 11.5%), activation
ORs are bounded at ~3% by P8-B batching (+1.1% by removing 37% of them),
chunk calls are <0.1% by the merge tests, word/group scanning is ~6% by the
chunk and heat tests, and the L1i share is the 20% BOLT removes.

Consequences:
- **Op evaluation is 57% of instructions and, because it also accounts for
  58% of L1i misses, a large share of time (~50-60%), not 13%.**
- Chunk call overhead is not measurable: 25->13 and 25->50 chunks are both
  within +-0.1%, so the 25 calls cost <0.1% of a step.
- Activation ORs are 14% of instructions but cost ~3% of time (measured by
  P8-B activation batching: removing 37% of the static ORs gave +1.1%
  isolated, +0.2% under LTO, -1.7% under PGO). They are cheap 1-byte RMWs
  on a 100-byte array that stays in L1 and overlap with the op stream.
- Word/group scanning is 3.4% of instructions but 26% of mispredicts; its
  time share is ~4-6%.
- Commit is 1.8% of instructions but 3.2% of time (data misses + nested-loop
  mispredicts).
- Cache stalls are counted inside the item that causes them; the total
  L1i-fetch waste is the ~20% that BOLT removes. D1/LL contribute <2%.

## 3. P18-C: ablations

All prefix numbers are 5-round round-robin in one locked session, 200k
cycles, UART prefix `1d40202d...` on every run, `wall/user <= 1.01`.

| ablation | change | prefix speedup | verdict |
|---|---|---:|---|
| chunk merge 25->13 (`--settle-chunk 8`) | 13 calls | 0.9996x | no call-cost problem |
| chunk merge 25->50 (`--settle-chunk 2`) | 50 calls | 1.0011x | noise |
| chunk merge 25->4 (`--settle-chunk 25`) | 4 calls | 0.9817x | worse layout |
| chunk merge 25->1 (`--settle-chunk 100`) | 1 call | 0.9278x | -7.2%, worse |
| activity word width | bound: word checks are 1.2-1.5% Ir, 2.7-3.0% L1i | <=2% | below gate; not built |
| scan order / heat reorder | topological heat sort | 0.9686x | worse |
| commit candidate vs direct scan | `--no-commit-changed` | 0.8855x | candidate list is worth 11.5% |
| field layout | P8-D: -0.95% | - | already measured negative |
| activation batching | P8-B: k=4 | +1.1% isolated | absorbed by LTO |
| compiler -O2 | same code | 1.0055x | noise |
| compiler -Os | 1.02 MB text | 0.9719x | worse |
| compiler -Oz | 0.95 MB text | 0.9524x | -4.8%, worse |
| **BOLT layout** | P11 recipe, our own build | **1.2495x** | **KEEP (build-level)** |

BOLT detail: `-reorder-blocks=ext-tsp -reorder-functions=hfsort
-split-functions -split-all-cold`, trained with 8 full runs at 50 kHz
(`perf2bolt -ba`, 82k objects). Full-image A/B: 4.083 -> 3.279 s,
**1.2450x**, 3 rounds, UART golden. Cachegrind: Ir -2.2%, L1i misses -24.8%,
mispredicts -5.7%, text hot/cold 616K/411K (from 1,005K).

No structural item reached the 2% prefix promotion bar, so none went to a
full-image A/B. BOLT's 1.25x was confirmed on the full image.

## 4. Verdict

**Do not change the codegen.** The 87% "fixed" time is not a set of
removable bookkeeping instructions: it is the issue + fetch cost of a large,
scattered op stream. Per step the model executes ~27k instructions over
~169 KB of code; each of the 123 active groups lives in a ~1.3 KB body and
the 25 `settle_cN` functions are spread over 1 MB. Reducing any single
bookkeeping item is worth <2%; the only measured large lever is how that
code is laid out.

Recommendation: ship the P11 BOLT recipe for the plain build (1.245-1.270x,
no model change, maintained with the same 200k/full-image training data),
or keep the P8 PGO+v3 build (1.034x over the frozen reference). The measured
ceiling on codegen-level fixed-cost removal on this design is ~1-2%.

## Artifacts

- `bench/p18_bench.py`, `bench/p18_rr.py`: locked timing, UART check.
- `bench/p18_probe.py`: TSC phase/chunk + dynamic counters (measurement only).
- `bench/p18_annotate.py`: cachegrind per-line attribution.
- `bench/p18_micro.c`: TSC frequency and branch-penalty calibration.
- `bench/p18_freq.py`: APERF/MPERF attempt (returns 0 on this host).
- `bench/results/p18/`: raw JSON/txt summaries (large sim files ignored).
