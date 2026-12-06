# P1 profile: intra-group node activity and the P2 go/no-go

Date: 2026-12-05. Worker P1 (`p1-profile`, base master `793067e`).
Status: **NO-GO for P2 (intra-group sub-cone activation).** The measured
active-op reduction is 17.8% (below the 20% gate), and a measurement-only
gated prototype is 80.7% slower than the isolated baseline on the full NPC.

All timings below were taken on core 3 under
`flock /home/abc/gsim-probe/build.lock`, with no other NPC/Verilator/GSIM
process visible and `wall/(user+sys) <= 1.15`. Absolute walls are host-local;
only ratios are used.

## 1. Method and artifacts

Frozen inputs (copied, not regenerated):

- EIR `out/eir/npc.eir.json`, sha256 `6da3283d...` (M 9,324, F 126,536).
- Groups `out/eir/npc.groups.g320.json`, sha256 `c152102b...`
  (518 groups, 320-op cap, 35-node cap).

Instrumentation added to `gen/eir/codegen.py`, all opt-in; the default model
source is byte-identical to the frozen Stage 2 build (verified by `cmp`):

- `--profile-phases`: `__rdtsc` per phase, plus sampled (every 128th cycle)
  per-chunk settle ticks. Dumped by a destructor to `$GSIM_PROFILE_DUMP.*`;
  `bench/npc_main.cpp` is unchanged.
- `--profile-nodes`: shadow value compares, per-node actual change counts,
  conservative and oracle node-evaluation counts, per-group/per-node entry and
  run-length counters, histograms. A parallel mask machine mirrors what P2
  would emit; values and UART stay bit-identical.
- `--gate-nodes`: measurement-only P2 prototype. It actually evaluates only
  the masked nodes. Correct on the 200k UART prefix and the full image
  (513 B sha `0a299bbf...`, checksum `201d82f4a3363350`, halt
  `0x80003aa6`, 1,510,403 cycles).
- `--ablate-groups`: measurement-only group omission, used for the ablation
  below; never a candidate.

Counter validation: the instrumented `ops_entered` equals the `--profile`
`ops_evaluated` exactly (37,883,796,357 on the full image), so the node counters
partition the same A.

Baseline reproduction: 200k prefix UART sha `1d40202d...`, full UART
`0a299bbf...`, A = 25,082 ops/cycle, G = 194.7 checked / 103.7 active.

## 2. Phase split

Isolated full-image A/B, 3 interleaved rounds: baseline median 6.0963 s,
`--profile-phases` median 6.1845 s. Instrumentation overhead is **+1.45%**, the
cost of three `rdtsc` per step plus chunk guards.

| phase | share |
|---|---:|
| pre-edge settle | 1.78% |
| commit | 9.36% |
| post-edge settle | **88.85%** |

Post-edge settle is the whole game: commit activates reg readers, and the
next pre-edge has only 1.8% of the work. The chunk ticks are concentrated in
the low chunks (chunk 13: 15.4% of post ticks, 32 groups / 714 nodes /
6,526 ops; chunk 0: 15.1%, 32 groups / 644 nodes / 6,944 ops; chunk 1:
14.3%). No single chunk dominates; the top 3 of 17 carry 44.7%.

## 3. Per-node activity under conservative gating

Two bounds are reported. The first is the optimistic one: seed only the direct
readers and propagate to same-group consumers. It is **not sufficient** with
stack locals: a consumer needs its same-group producer cone evaluated, and a
producer that is skipped leaves its local uninitialized. A gated build with
direct seeds does not boot (UART empty).

The second is the bound that P2 can actually emit with stack locals and "no new
fields for group locals": seeds are closed under both producer and consumer
edges, precomputed per (activation source, target group). It is the headline.

| metric | optimistic (direct seeds) | **P2-correct (closed seeds)** |
|---|---:|---:|
| A with gating, ops/cycle | 14,589 | **20,619** |
| A_cons / A | 0.582 | **0.822** |
| active-op reduction | 41.8% | **17.8%** |
| mean n_eval / mean n per entry | 0.528 | **0.761** |
| ops-weighted eval ratio | 0.581 | **0.822** |
| entries with all nodes evaluated | 23.6% | **62.1%** |
| entries with zero nodes evaluated | 0.2% | 0.2% |

`n_eval/n` deciles (P2-correct, by entries; ops-weighted is nearly identical):
62.1% of entries are 0.9-1.0; the remaining 38% spread over the lower deciles
(5.4% in 0.0-0.1, 4.5% in 0.1-0.2, 4.3% in 0.2-0.3, 4.0% in 0.5-0.6, and so
on). There is no clean "most nodes are cold" mode.

Group heterogeneity: 362 of 518 groups have mean `n_eval/n > 0.9`, 45 are
below 0.5 and only 18 below 0.25. Median group ratio is 1.0. Most groups are
fully dirty almost every time they are entered; a minority carries the whole
opportunity.

Entry structure: `sum p_g = 103.66` entries/cycle. 92 groups have
`p_g <= 0.01`, 226 `<= 0.10`, 463 `<= 0.50`. Entries are not extremely
concentrated: top 10 groups = 9.5% of entries / 12.7% of evaluated ops, top 50
= 37.1% / 37.1%, top 100 = 54.9% / 54.7%, top 200 = 78.2% / 76.5%. A hot set
exists but is broad.

Node evaluation run lengths (consecutive entries of the node's group in which
the bit is set): 96.2% of evaluations are in nodes with mean run >= 2, 91.3%
>= 4, 83.2% >= 8, 77.3% >= 16; median node mean run 61.1. Most branch sites are
highly predictable. Misprediction is therefore not the main reason gating
loses: full-entry dominance, per-node branch/OR overhead and code layout are.

## 4. What work would be skipped, and is it expensive?

Skipped evaluations at the P2-correct bound: 6.740e9 node ops, 4,462.7
ops/cycle, 17.8% of A.

| op class | share of skipped ops |
|---|---:|
| cheap: mux 31.8%, eq 17.5%, and 15.9%, slice 7.8%, or 7.4%, not 6.5%, zext 5.2%, rest 5.4% | **95.3%** |
| add/sub/mul/div/mod | 3.9% |
| shift (shl/shr/sar) | 0.4% |
| compare (lt/le/gt/ge) | 0.4% |
| other | 0.0% |

Width: 99.5% of skipped ops are <= 64-bit, 0.5% are 128-bit, ~0.0% are wider
than 128 bits. Skipped `mem_read` address-tree ops are zero; 1.36 memory
accesses/cycle are skipped. By node kind: 58.2% comb, 41.8% reg next-state.

This is the same message as P3: the savable op count is dominated by cheap
ops that GCC already folds; static/active A overstates the wall that can be
removed. The biggest single skipped nodes are mux/eq loops in groups 94/95/506
(e.g. node 1631: 62 ops = 31 mux + 31 eq, evaluated once in 1.51M entries).

Output liveness: the eight named `npc_main` drivers (nodes 6469, 6470, 6471,
6472, 6482, 6496, 6497, 6498) cost **5.47 active ops/cycle = 0.022% of A**
(per-cycle outputs 2.08, halt-only 1.69, unread outputs 1.69). Lazy output
evaluation cannot reach the 2% bar.

## 5. Skip-group ablation (measurement only)

Requested ablation: omit hot group bodies. It is not usable as a c_op probe
on this model.

| variant | groups omitted by | A after ablation | wall vs 0.8585 s prefix |
|---|---|---:|---:|
| skip8e | top 8 by entries | 5,128.6 | 0.2346 s (0.273x) |
| skip16e | top 16 by entries | 4,038.4 | 0.1854 s (0.216x) |
| skip8w | top 8 by entries*ops | 14.7 | 0.0651 s (0.076x) |
| z8 | top 8 zero-node-out-edge groups | 527.5 | 0.0724 s (0.084x) |
| z76 | all 76 zero-node-out-edge groups | 527.4 | 0.0705 s (0.082x) |

Omitting 8-16 hot groups removes 78-99.9% of A, not the 8-15% those groups
contain statically: the groups are control-critical, so downstream activity
collapses. The same happens for groups with no cross-group comb consumers:
their reg next-state is read by other groups through commit activation, which
`node_ext` does not model. There is no semantically neutral group to omit.

Naively dividing the wall delta by the skipped static ops gives 1.64 ns/op,
which is not a per-op cost. Dividing by the **actual** A delta gives
0.172-0.177 ns/op; that is the only useful reading and it is consistent with
the no-intercept g-series fit below. The definitive number is the gated
prototype in section 7, not this ablation.

## 6. Cost calibration (isolated, core 3, 3 rounds)

Group-cap series, `--profile --dirty-regs`, 200k prefix:

| groups | A (ops/cyc) | G checked | wall (s) |
|---|---:|---:|---:|
| g64 | 13,496.2 | 558.6 | 0.9093 |
| g128 | 17,044.8 | 352.3 | 0.8606 |
| g192 | 19,693.7 | 252.5 | 0.8572 |
| g256 | 21,909.7 | 221.8 | 0.8975 |
| g320 | 23,064.8 | 186.2 | 0.8672 |

Fit `wall = c0 + c_op*A + c_chk*G` (ns per execution cycle):

- 3-parameter: `c0 = 1866`, `c_op = 0.0888`, `c_chk = 2.659`; residuals
  -0.3% .. +1.9%; `corr(A,G) = -0.973`.
- No-intercept: `c_op = 0.1577`, `c_chk = 4.414`.
- Ablation actual-A delta: `c_op = 0.172-0.177`.

The A/G design is collinear (smaller caps trade fewer checks for more ops), so
`c_op` is not sharply identified. Treat `c_op` as 0.09-0.17 ns/op; 0.16 is
the best single number.

Dispatch microbenchmark (`experiments/p1/microbench.cpp`, 18 nodes / 242 ops,
-O3, core 3, median of 3 runs):

| case | ns/entry | derived |
|---|---:|---|
| ungated body | 20.5 | -- |
| ordered `if`, burst8 masks, p=0.5 | 15.3 | c_test 0.26 ns, saves 5.2 ns/entry |
| ordered `if`, burst8, p=1.0 | 20.2 | c_test 0.01 ns |
| ordered `if`, random masks, p=0.5 | 42.2 | c_test 1.77 ns, loses 22 ns/entry |
| `while`+ctz, p=1.0 | 24.3 | c_disp 0.24 ns |
| `while`+ctz, burst8, p=0.5 | 19.3 | c_disp 0.97 ns |

So per-node testing is nearly free when masks are predictable and very
expensive when they are not; a 50% random bit pattern loses badly. The real
node run lengths are long for most evaluations (section 3), and at p=1 the
ordered `if` form is neutral in a small function. The real-model regression
therefore points at per-node branch/OR work on 62% full entries plus the
+25% `.text` / code-layout cost, not at branch misprediction.

## 7. Definitive measurement: the gated prototype

`--gate-nodes` against the frozen model, closed seeds, ordered `if`, dirty
registers, correct prefix and full UART:

| build | wall (s) | ratio | .text (B) | model.cpp (B) |
|---|---:|---:|---:|---:|
| baseline (isolated) | 6.0963 | 1.000 | 1,463,248 | 8,365,868 |
| gated prototype | 11.0169 | **1.807** | 1,827,661 | 9,580,431 |
| gated prefix (200k) | 1.4090 | 1.625 (vs 0.8672) | | |

Net wall change: **+80.7%** on the full image, **+62.5%** on the prefix.
Correctness is bit-identical, so this is not a semantic artifact; it is the
conservative mask cost plus dispatch/code-layout cost.

Decomposition of why: skipped work is 4,463 ops/cycle (17.8% of A). At
`c_op = 0.17` that is ~758 ns/cycle of saved work. The measured regression is
~3,258 ns/cycle. The extra ~4,000 ns/cycle is per-node branch/OR work plus the
+25% `.text` and the resulting code-layout/I-cache cost; it is not branch
misprediction, because the measured node run lengths are long (77% of
evaluations have mean run >= 16) and ordered `if` is neutral at p=1 in the
microbenchmark. The implication is not "try another dispatch form": the
`while`/ctz form is slower than ordered `if` in every microbenchmark case
above.

## 8. Go/no-go

**NO-GO. Cancel P2's intra-group sub-cone work.**

- Headline active-op reduction: **17.8%** (`A_cons/A = 0.822`), below the 20%
  gate. The optimistic direct-seed bound is 41.8%, but it is not correct with
  stack locals.
- Net wall: **+80.7%** measured on the full image with a correct prototype
  (`+62.5%` prefix). No dispatch variant is likely to recover a 1.8x
  regression.
- Bottleneck: (a) high `n_eval/n` caused by the producer/consumer closure
  (62% of entries are fully evaluated, 82% ops-weighted), and (b) dispatch /
  branch / code-layout cost on the remaining savings. (c) The skipped ops are
  95.3% cheap (mux/eq/and/slice/zext), so even a successful skip buys little
  wall, matching P3's finding.

A persistent-local variant (promote group locals to fields so producers need
not be re-evaluated) would remove the closure, but it is a different design
("no new fields for group locals" is violated), needs extra per-node storage,
and still faces the dispatch and cheap-op problems before it could reach 10%.

## 9. Risks and uncertainty

- The 1.45% phase instrumentation overhead is disclosed; phase shares are from
  the instrumented build. Chunk ticks are sampled every 128th cycle.
- Node counters are deterministic; a single full instrumented run reproduces
  the same A/G as the `--profile` baseline exactly.
- The gated prototype is the strongest evidence but is ordered-`if` only.
  Microbenchmarks show the alternative `while`/ctz form is worse, so the
  conclusion is robust to dispatch form.
- The skip-group ablation is invalid for c_op because the model is highly
  interdependent; this is documented rather than corrected by another
  semantics-breaking build.

## 10. Reproduce

```sh
# baseline and instrumentation builds (all inside the shared lock)
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 --out out/stage3/base \
    --dirty-regs
python3 -m gen.eir.codegen ... --out out/stage3/phase --dirty-regs \
    --profile-phases
python3 -m gen.eir.codegen ... --out out/stage3/pnodes --dirty-regs \
    --profile --profile-nodes
python3 -m gen.eir.codegen ... --out out/stage3/gate --dirty-regs --gate-nodes

# run with isolation
GSIM_PROFILE_DUMP=out/stage3/profile/full4 \
  python3 experiments/p1/timed.py --rounds 1 -- \
  out/stage3/npc_pnodes IMAGE --uart-out out/stage3/uart.bin

# analysis (reads only small artifacts)
python3 experiments/p1/analyze.py
```

Artifacts: `bench/results/stage3/p1/` (`full.nodes.csv`,
`full.groups.csv`, `full.summary.json`, `phase.phases.json`,
`calibration_groups.json`, `ablation_hot_groups.json`,
`ablation_zero_out_groups.json`, `output_liveness.json`,
`optimistic_forward_only.json`, `analysis.json`, microbench runs).
