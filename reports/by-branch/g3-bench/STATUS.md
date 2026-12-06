# G3 STATUS -- NPC baseline reproduction and A/B runner

State: **done** (deliverables 1-4 complete; GSIM build succeeded; prototype
A/B infrastructure ready, valid prototype blocked on G2 model).
Date: 2026-12-05. Branch: `g3-bench`. Worktree: `/home/abc/gsim-sv-proto-g3`.

## 1. Bottom line

| Item | Reported baseline | Reproduced now | Verdict |
|---|---:|---:|---|
| Verilator wall | 12.72 s | **13.328 s** median (3x interleaved) | not exact; 4.8% slower |
| GSIM wall | 2.53 s | **3.013 s** median (3x interleaved) | not exact; 19% slower |
| Cycles | 1,744,054 | **1,510,403** | not reproduced |
| Speedup | 5.03x | **4.42x** | same order, not exact |

The current direct-NPC image and current NPC build are internally consistent:
Verilator and the fresh GSIM build produce the **same UART stream byte-for-byte,
same halt PC, same halt code, and the same cycle count** (1,510,403) on the same
image. The historical 12.72/2.53/1,744,054 triple cannot be recreated because the
image/build that produced 1,744,054 is not present; see section 3.

## 2. Environment and resource discipline

- Host: Intel Core Ultra 9 275HX, 24 cores, shared. Kernel reports one thread/core.
- Host load during final A/B: 0.70-1.16 before, 0.91-1.15 after; `free -g`
  available 15 GB. All runs pinned with `taskset -c 2`.
- All builds serialized with `flock /home/abc/gsim-probe/build.lock`, pinned to
  `taskset -c 0,1`, `NPROC=2`, `CONFIG_GSIM_THREADS=1`, logs under
  `bench/logs/`. No large `/tmp` workRoot was used.
- `/home/abc/ysyx-workbench/npc` was not edited. GSIM was built in a separate
  git worktree, `/home/abc/npc-gsim-bench` (NPC tree at
  `/home/abc/npc-gsim-bench/npc`, detached at `1f637c155`).

## 3. Historical 1,744,054 investigation

Searched all of `/home/abc` for `microbench*.bin`, build logs, shell history,
NPC/RTLMeter result directories, and the number `1744054`.

- The only textual mention is
  `/home/abc/gsim-probe/PR-mt-detailed.md:493`: "RV64GC, **64 MiB**, ... AM
  `microbench` test size, 1,744,054 cycles", with Verilator 12.72 s and GSIM
  2.53 s.
- The current NPC build config is **128 MiB**
  (`CONFIG_NPC_RAM_SIZE=0x08000000`), and the current microbench image gives
  1,510,403 cycles. The 64 MiB note indicates the historical run was a different
  build-era configuration.
- Only one direct-NPC microbench image exists on disk:
  `/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin`.
  Other `microbench*.bin` files are `ysyxsoc`/`rocket`/`NutShell` targets, not
  the direct-NPC image.
- Shell history only shows `make ARCH=riscv64gc-npc mainargs=test run`; no
  other image name or flag set. Microbench objects are dated 2026-11-01, the ELF
  2026-12-02, and the `.bin` 2026-12-04, so the 1,744,054 image may have been
  relinked/overwritten. It is not recoverable from this host.

Decision: do not stall on the historical number. All measurements below use the
exact current image/hash.

## 4. Reproducible inputs

Image (direct-NPC microbench, `mainargs=test`):

```
path   /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin
sha256 36410da9d61b5a913e50c83902e47eda4e43f7ee0101c29179c9b164e2eb9ea9
bytes  30456
elf    .../microbench-riscv64gc-npc.elf
image .text 21882 B (readelf -S)
```

Baseline Verilator executable:

```
path   /home/abc/ysyx-workbench/npc/build/2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991/ysyx_26030103_npc
sha256 387dc87b7f41e74e3b4cb7dc2af605e8d9557d8d6f82144f9d2f55d2415be8cb
sim .text 1853308 B
CONFIG_HASH      2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969
BUILD_SIGNATURE  0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991
```

Baseline build flags recorded in `build-signature.txt`: g++ 16.2.1, `CC_OPT=-O3`,
Verilator 5.054, `VERILATOR_OPT_FLAG=-O3`, `CONFIG_TRACE=n`, `CONFIG_DIFFTEST=n`,
`CONFIG_SIM_BACKEND_VERILATOR=y`.

GSIM executable:

```
path   /home/abc/npc-gsim-bench/npc/build/0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/gsim
sha256 6909e1f74ab8cc45a9fe6c1293d561738061f954be40cfb6e0a1cd96aa3ae904
sim .text 816104 B
model source 26718524 B in 1 *.cpp (riscv32e_npc_SimTop0.cpp)
CONFIG_HASH      0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b
BUILD_SIGNATURE  623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85
.config sha256   723b81d8f7d0d7d6026251202edf9da62111e1fd514230684848d895fe254b88
```

GSIM build inputs: `CONFIG_SIM_BACKEND_GSIM=y`, `CONFIG_SIM_BACKEND_VERILATOR=n`,
`CONFIG_GSIM_THREADS=1`, `CONFIG_GSIM_CXX=clang++`, `GSIM_OPT_FLAG=-O3`,
`GSIM_CXX_STD=c++26`, gsim `master-2026-11-26-3fe6ce6`, clang 23.1.5,
no trace/difftest. The GSIM backend hides/removes only debug/perf/log options;
all CPU hardware parameters are identical to the Verilator config
(`SIM_BACKEND_*` are the only value changes in `NPCConfigEffective.json`).
GSIM emission: 1033 supernodes, 10246 nodes, `Timer.main().total = 5670 ms`.

## 5. Measured results

### Final 3x interleaved A/B (corrected `.text` = simulator executable)

Artifact: `bench/results/ab-final/results.json`, `report.md`; raw per-run
stdout/stderr/UART under `bench/results/ab-final/round-0[1-3]/<sim>/`.
`taskset -c 2`; interleaved run order baseline/GSIM each round.

| Simulator | Runs | Wall median s | Wall min/max s | User median s | Cycles | Halt PC | UART sha256 (16) | Sim .text B | Model src B |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|
| baseline Verilator | 3 | 13.328 | 13.306 / 13.414 | 13.255 | 1,510,403 | 0x0000000080003aa6 | 0a299bbfbc1b5533 | 1,853,308 | 0 |
| GSIM | 3 | 3.013 | 3.011 / 3.028 | 2.833 | 1,510,403 | 0x0000000080003aa6 | 0a299bbfbc1b5533 | 816,104 | 26,718,524 |

Speedup on medians: **4.42x**. `checks.enabled=true`,
`checks.passed=true`, `mismatches=[]`.

Full UART SHA-256 (both simulators):
`0a299bbfbc1b5533f05cf5f1531d69ede36c1b5f8d940db8d5d1506207b76e5e`.
Combined checksum (UART + PC + halt code + cycles):
`dd8b522e5a9adceb7d1d5c3306b302c9dc8cabd868a5175089cd5e389bbec3e3`.

### Baseline-only 5x

Artifact: `bench/results/baseline-verilator/results.json`, `report.md`.

| Runs | Wall median s | Wall min/max s | User median s | Cycles | Halt PC | UART sha256 (16) |
|---:|---:|---:|---:|---:|---|---|
| 5 | 13.229 | 13.094 / 13.619 | 13.164 | 1,510,403 | 0x0000000080003aa6 | 0a299bbfbc1b5533 |

The earlier 5x interleaved A/B (before the `.text` correction) gave baseline
13.230 s and GSIM 2.998 s (4.41x) with identical UART/PC/cycles; the 3x numbers
above are the final artifact.

## 6. Checksum definition

`run_one.py` records separate SHA-256 hashes of raw stdout and raw stderr, then
selects the UART stream:

- Verilator NPC UART `$fwrite` goes to fd 2 (stderr).
- The GSIM harness prints UART characters to stdout (fd 1).
- Auto-detection picks the stream containing `Running MicroBench` and slices the
  UART character stream from `======= Running MicroBench` through the
  `Total  time:` / `MicroBench PASS|FAIL` line, excluding harness progress and
  the `HIT ... TRAP` line.

Hashes:

```
uart_sha256 = SHA256(exact UART character bytes)

combined_sha256 = SHA256(
  "gsim-sv-bench-v1\0" +
  "uart\0"            + uart_bytes + "\0" +
  "halt_pc\0"         + BE64(halt_pc) + "\0" +
  "halt_code\0"       + BE64(halt_code) + "\0" +
  "cycles\0"          + BE64(cycles) + "\0")
```

`halt_code` is GPR a0; a GOOD TRAP is recorded as 0, a BAD TRAP is parsed from
`code = N`. Timing text is never hashed. Raw byte-for-byte copies are kept as
`stdout.raw`, `stderr.raw`, and `uart.txt` for every run.

## 7. Commands

Build config + GSIM (both under `flock` and `taskset -c 0,1`, `NPROC=2`):

```sh
flock /home/abc/gsim-probe/build.lock bash -c \
  'cd /home/abc/npc-gsim-bench/npc && PATH=/home/abc/.local/bin:$PATH \
   taskset -c 0,1 make npc-config NPROC=2 NPC_CONFIG_GEN_JOBS=2 \
   NPC_BUILD_TOOLS_JOBS=2 KCONFIG_CONTRACT_JOBS=2'

flock /home/abc/gsim-probe/build.lock bash -c \
  'cd /home/abc/npc-gsim-bench/npc && PATH=/home/abc/.local/bin:$PATH \
   taskset -c 0,1 make gsim NPROC=2 GSIM_EXTRA_ARGS='
```

Runner usage (one simulator / one image):

```sh
python3 bench/run_one.py --name verilator --image <image> --repeat 3 --cpus 2 \
  --out-dir <dir> --json <dir>/run.json -- <sim-executable>
```

Interleaved A/B (3x, with generated model source size):

```sh
python3 bench/run_ab.py \
  --image /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
  --baseline <verilator-binary> \
  --gsim <gsim-binary> \
  --runs 3 --cpus 2 --out-dir bench/results/ab-final \
  --model-dir "gsim=<...>/gsim_model" \
  --build-config <verilator-build-signature.txt> \
  --build-config <gsim-build-signature.txt>
```

`run_ab.py` interleaves candidates, reports median/min/max, writes
`results.json` + `report.md`, and exits nonzero if UART hash, halt PC, halt code,
or cycle count differ from the baseline (unless `--no-check`).

## 8. Prototype A/B preparation (G2 model integration)

New files:

- `bench/proto_build.py` -- runs G2 `gen.codegen` on an IR, compiles the lead's
  `bench/npc_main.cpp` harness, and writes `build.json`, `build-signature.txt`,
  and `build.log`. The signature covers IR sha256, model `.h/.cpp` sha256,
  harness sha256, generator file hashes and git revision/dirty flag, compiler
  and version, flags, max-supernode, and profile flag. Binary sha256 and `.text`
  are recorded too.
- `bench/proto_ab.py` -- builds one prototype per `--caps` value
  (`proto-<cap>`), compiles each, then calls `run_ab.py` with all of them on the
  same image and interleaved rounds. It writes `builds.json` and `builds.md`
  next to the A/B `results.json` and `report.md`.
- `bench/run_ab.py` -- `--prototype` is now repeatable and accepts
  `NAME=COMMAND`; multiple variants share one interleaved run. Added
  `--build-metadata PATH` (embeds `build.json` in `results.json`) and a
  `deltas` section with per-candidate `cycles_delta`, `cycles_ratio`,
  `wall_speedup`, sim `.text`, and model source bytes.

Usage once a valid model exists:

```sh
python3 bench/proto_ab.py \
  --image /home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin \
  --baseline <verilator-binary> --gsim <gsim-binary> \
  --gen-dir <G2-or-lead-worktree> --ir <npc.ir.json> \
  --harness <lead-worktree>/bench/npc_main.cpp \
  --caps 1,35 --runs 3 --cpus 2 \
  --out-dir bench/results/proto-ab
```

Validation performed:

- Simple fixture: `proto_build.py` generated `model.cpp`, compiled it with a
  five-vector test harness, and the output matched
  `tests/fixtures/simple_trace.txt` exactly.
- A/B plumbing: a fake four-candidate run (baseline, gsim, proto-1, proto-35)
  produced `results.json` + `report.md`, passed all checks, and emitted the new
  deltas.
- NPC probe: see `bench/results/proto-probe/report.md`. A local generator
  snapshot with wide-integer support produced a 14 MB model and a working
  executable. Capped at 2,000,000 cycles it takes 51.9 s, reaches
  `MicroBench FAIL` (`sieve` fails, other tests pass), and never asserts
  `trap_valid`. **This is not a valid A/B result**; it is evidence that the
  build/capture/hash path works and that G2 still has a functional bug.

Current prototype blockers (2026-12-05 15:40):

- The lead's current `gen/codegen.py` rejects every width above 64: generation
  succeeds but the model constructor aborts with 1,007 `unsupported` reasons on
  `out/npc_fallback.ir.json`. It cannot run the NPC.
- The previous snapshot with wide support (the one used for the probe) reaches
  MicroBench but fails `sieve` and never halts, so it fails the correctness gate.
- `out/npc_fallback_min.ir.json` is not usable as-is: several required top-level
  outputs (`uart_tx_valid`, `trap_valid`, `trap_pc`, `debug_gpr_rdata`,
  `debug_commit`, ...) have no driver. The pruner kept the ports but dropped
  their fan-in. Use the full fallback IR until G1/G2 fix this.
- No valid prototype A/B is possible until G2 supplies a model that reaches a
  good trap with matching UART.

## 9. Blockers / risks

- No hard blocker. GSIM built and ran.
- Historical 1,744,054 image/build is missing; 12.72/2.53 are not exactly
  reproducible. This is documented rather than treated as a failure.
- The GSIM build log contains nonfatal CMake "Disagreement of the location of
  the 'std' module" messages from the KconfigContract self-check; the build
  still completed with exit 0 and produced a working simulator.
- Host is shared; single-run wall noise is a few percent. The final A/B is 3x
  interleaved on the same image and produces identical functional results.
- GSIM config removes NPC perf counters/log/trace/difftest because the GSIM
  backend does not support them. CPU hardware parameters otherwise match; cycle
  count and UART match the Verilator baseline exactly.
- Observed at 15:26: a `tests/diff/run_diff.py` caller already held
  `flock /home/abc/gsim-probe/build.lock` and the script took the same lock per
  case, so the lock self-deadlocked. The stuck run was stopped externally.
  Do not take the build lock inside a process that already holds it.

## 10. Done flag

**DONE for G3 scope.** `bench/run_one.py`, `bench/run_ab.py`,
`bench/proto_build.py`, `bench/proto_ab.py`, baseline reproduction, GSIM
build/run, prototype build/run plumbing, `STATUS.md`, JSON/Markdown results,
and raw UART captures are all in this worktree. A valid NPC prototype A/B
remains blocked on the G2 model, with the exact failure recorded above. No
merge, no PR, no changes to `/home/abc/ysyx-workbench/npc`.
