# Stage 2 E4 bench status

Updated: 2026-12-05 (E4 harness ready; Stage 1 base reproduced).

## Stage 2 E4 (active)

Worktree `/home/abc/gsim-sv-proto-s2e4`, branch `e4-bench` (from `f98969a`).
Owns `bench/stage2.py`, `bench/stage2_check.py`, `bench/stage2_compare.py`,
`bench/data/stage2_golden_uart.bin`, plus the copied Stage 1 harness.

### Delivered

- `bench/stage1.py`, `bench/stage1_check.py`, `bench/stage1_compare.py` copied
  from `n4-bench` (`4262e14`) unchanged (sha256-identical to the branch).
- `bench/data/stage2_golden_uart.bin`: the 513-byte golden UART from the frozen
  Stage 1 `ab-final` baseline, sha256
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`.
- `bench/stage2.py`: `--eir/--ir`, `--groups <path|auto>`, `--cap`,
  `--codegen-module` (default `gen.eir.codegen` for EIR, `gen.codegen` for v1),
  `--codegen-arg`, `--mode {prefix,full,both}`, `--prefix-cycles 200000`,
  3-round interleaved A/B, `--reuse-model`, per-mode and aggregate
  `results.json`/`report.md`.
- Prefix mode runs `npc <image> <cycles> --uart-out <file>`; a nonzero exit at
  the cycle cap is expected. It requires nonzero bytes, an exact prefix of the
  513-byte golden UART, and no mismatch; `first_mismatch` plus observed/expected
  bytes are preserved in `results.json` and `report.md`.
- Full mode reuses every Stage 1 golden check (UART 513 B sha
  `0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`,
  checksum `201d82f4a3363350`, halt PC `0x80003aa6`, halt code 0, 1,510,403
  cycles) and the 3-round A/B on `taskset -c 2`.
- Missing EIR codegen (`workspace/gen/eir/codegen.py`) returns a clean
  `PENDING` result and exit 0, with no build attempted.
- `bench/npc_main.cpp` now prints `GSIM_PROFILE` counters on the cycle-cap exit
  as well as on trap, so prefix builds report A/G. No other behavior changes.
- All codegen/compile/NPC steps use `flock /home/abc/gsim-probe/build.lock`,
  300 s per-step timeout, process-tree kill, and the `> 6 GiB` memory check.

### Commands

```sh
python3 -m py_compile bench/stage2.py bench/stage2_check.py \
    bench/stage2_compare.py

python3 bench/stage2.py \
    --eir out/stage2/probe.eir.json --groups auto --cap 35 \
    --mode both --out out/stage2/pending-probe

python3 bench/stage2.py \
    --ir /home/abc/gsim-sv-proto/out/stage1/npc-n1.ir.json \
    --codegen-module gen.codegen --cap 35 \
    --mode both --prefix-cycles 200000 --rounds 3 \
    --label stage1-base --out out/stage2/base

python3 bench/stage2_check.py out/stage2/base --require-raw
python3 bench/stage2_compare.py out/stage2/base
```

The `--eir` probe prints
`status: PENDING (codegen module gen.eir.codegen not found yet ...)` and
exits 0; `stage2_check` reports PENDING for it.

### Stage 1 base result (`out/stage2/base`, N1 IR, `gen.codegen`, cap 35)

| mode | status | wall s | cycles | UART B | UART sha256 | checksum | halt PC | code | F | M | C | A | G chk/act | .text B | model src B | RSS KiB |
|---|---|---:|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| prefix 200k | PASS | 2.485 | 200,000 | 80 | `1d40202d17914577...` | `230ece591ef86f64` | - | - | 98,475 | 16,672 | 47,592 | 9,142 | 701/327 | 1,557,096 | 9,192,280 | 136,688 |
| full | PASS | 20.328 | 1,510,403 | 513 | `0a299bbfbc1b5533...` | `201d82f4a3363350` | `0x80003aa6` | 0 | 98,475 | 16,672 | 47,592 | 10,189 | 762/366 | 1,557,096 | 9,192,280 | 136,828 |

Full 3-round A/B (same host, live): Verilator 12.963 s, GSIM 2.890 s,
prototype **20.328 s** (0.64x Verilator, 0.14x GSIM). All three bit-identical.
Prefix run: 80 bytes matched the golden prefix exactly, first mismatch none.
The IR metrics (F/M/C/groups = 98,475/16,672/47,592/3,580) and `.text` are
identical to the frozen Stage 1 candidate; wall stayed at ~20.3 s while the
host Verilator moved 13.059 s -> 12.963 s, so this is a same-host reference,
not a new optimization.

`stage2_check.py out/stage2/base --require-raw`: PASS, 131 checks
(aggregate 2, prefix 8, full 121), 0 failures.

### Next

- E2/E3: pass `--eir <artifacts> --groups <path|auto> --cap N`; the harness
  builds `gen.eir.codegen`, runs the 200k prefix first, then full.
- Run the harness from this worktree with `--workspace
  /home/abc/gsim-sv-proto-s2e2` (or `-s2e3`) so `gen.eir.codegen` resolves in
  that worktree. Prefix A/G additionally needs this branch's
  `bench/npc_main.cpp`; without the timeout-profile print, prefix still passes
  on UART/cycles and full mode still reports A/G from the trap run.
- Do not run the 3-round A/B for non-frozen candidates; use
  `--mode prefix` or `--rounds 1` until a candidate is frozen.

---

# Stage 1 archive (lead)

## Stage 0 (frozen)

Correctness PASS; A/B 0.56-0.58x. Details: `M2-M3-REPORT.md`,
`bench/results/ab-proto/`.

## Stage 1 (active)

Program and metrics: `STAGE1-PROGRAM.md`. Full report: `STAGE1-REPORT.md`.

### Candidate (committed)

- IR: `out/stage1/npc-n1.ir.json` = N1 pipeline on the Stage 0 M2 IR
  (`fold,simplify,cse,alias,dce`): **98,475 ops** (from 137,836), 23,013 vars,
  C 47,592 with N3 grouping, wide >64 280.
- Codegen: Stage 0 `gen/codegen.py` + N3 `gen/group.py` (topological DP/refine,
  real cut cost). Commit `b33d50d`.
- Full NPC, N4 harness, 1 run: **20.128 s**, 0.69x vs Verilator 13.911 s,
  UART 513 B sha `0a299bbf...`, checksum `201d82f4a3363350`, halt
  `0x80003aa6`, 1,510,403 cycles. A=10,189 ops/cycle, G=762/366,
  `.text` 1,557,096 B, model 9.19 MB, RSS 136.7 MB.
- Baseline on the same harness: 24.171 s -> candidate is 1.20x faster than
  Stage 0; still 0.69x of Verilator.
- Artifacts: `bench/results/stage1/lead-n1-groupn3/`.

### Negative / not integrated

- N2 `bits`: width narrowing composes to a model that does not boot
  (0 UART at 2M cycles). Not accepted; N2 is bisecting. `patterns` alone is
  near-neutral on N1's IR (<100 ops) and unvalidated on the full NPC.
- N3 `375e0c1` codegen (64-bit/ctz, dirty commit, fusion, per-value lanes):
  root cause of the dead model was `active_.fill(0xFF)` initializing only 8 of
  64 bits; fixed in `34606e6`. Fusion/nofuse full measurements are pending.
  Stage 0 codegen + N3 grouping is the current candidate.
- N3 switch-chain code is uncommitted/experimental; not integrated.

### Gate assessment

- Gate 1: flat F 98,475 (not <20k); materialized M 16,672 (<20k). The original
  "<20k flat ops" target mixed GSIM nodes with primitive ops; see
  `STAGE1-REPORT.md` section 2.1.
- Gate 2: not met (0.69x vs >2x). Stop criterion (<1.2x) applies unless the
  fixed fusion codegen produces a validated step change.

## Session map

| Workstream | Session | Worktree | Branch |
|---|---|---|---|
| N1 IR reduction | `ses_dbab01e6bffeVey7XHkIdlXfct` | `/home/abc/gsim-sv-proto-n1` | `n1-reduce` |
| N2 expressions/bits | `ses_dbaae78c1ffeAXyK0cJ8x4V0Ro` | `/home/abc/gsim-sv-proto-n2` | `n2-expr` |
| N3 codegen/runtime | `ses_dbaae7625ffejRytIpJUO4lrmO` | `/home/abc/gsim-sv-proto-n3` | `n3-codegen` |
| N4 bench/correctness | `ses_dbab02c4cffe4AhMa5CD6o2esf` | `/home/abc/gsim-sv-proto-n4` | `n4-bench` |

N1 and N4 are complete. N2 is debugging the bits pass; N3 is measuring the
fixed fusion codegen. The lead integrates and owns the final A/B.

## Operational incidents

- Two wrong-IR `run_synth`/NPC runs hung at 100% CPU holding the shared build
  lock (N1 slice bug, N3 codegen active-init bug). Both were terminated;
  workers now use bounded `timeout` and 2M-cycle checks. `bench/stage1.py`
  defaults to a 300 s prototype timeout and kills the process tree.

## Stage 0 history (condensed)

G1 11/11 synthetic + 13/13 diff, G2 wide support 13/13, G3 baseline/GSIM A/B,
G4 subset/difftest/NPC checker. `fwrite` enable remains a v1 limitation; NPC
UART is compared from the pin stream.
