# P21: Rocket baseline and EIR (Verilator / GSIM / EIR)

Status: baseline complete (Verilator -O1/-O3, GSIM -O1/-O3), EIR section added
below. Same RTL and same image on all sides: the ready-to-run Rocket design
shipped with GSIM.

## Inputs

| input | path | sha256 |
|---|---|---|
| RTL (Verilator) | `ready-to-run/difftest/TestHarness-rocket.sv` (7,837,085 B) | `3e4e7e45c450d3136a7aaf2bfc9fddce8afb95065c0d56bcae8cffeccf4db20c` |
| FIRRTL (GSIM) | `ready-to-run/TestHarness-rocket.fir` | `e8a348cb09ac9b31e92747c5db913c7674aea19554079b4b0d5e9eafafbfd480` |
| image | `ready-to-run/bin/microbench-rocket.bin` (28,136 B) | `cc223e1a1608d3a95c96e2eae87e058455765bee08179f98c6d4e230660f86bc` |

GSIM tree: `/home/abc/xiangshan-gsim-bench/gsim`, HEAD `1267f2f`;
used read-only. The working tree already had a local `Makefile` edit that
compiles `MODE=0` at `-O1` (upstream is `-O3`); this report keeps the tree
default as the "GSIM -O1" row and adds an explicit `-O3` row via
`PGO_CFLAGS=-O3`. No GSIM file was modified.

Host: Intel Core Ultra 9 275HX, WSL2 Linux 6.18.33.1, 23 GB RAM, clang 23.1.5,
Verilator 5.054. All runs pinned to one core (`taskset -c 0`), one build and
one bench at a time (`build.lock` / `bench.lock` + `memguard.sh`).

## The 2,000,000-cycle window

`emu/emu.cpp` stops at `CYCLE_MAX_PERF` only when `PERF` or `PERF_CYCLE` is
defined, and the check runs only at a progress checkpoint
(`CYCLE_MAX_SIM / 100`). Plain `make run` therefore runs 4.2 M cycles for
Rocket, not 2 M. Both sides here were built with

```
-DPERF_CYCLE -DCYCLE_MAX_SIM=2000000
```

so `CYCLE_MAX_SIM/100 == 20000`, the checkpoint at cycle 2,000,000 fires, and
the harness returns 0 at exactly 2,000,000 cycles. `CYCLE_MAX_SIM` also sets
the progress percentage only; it does not change simulation behaviour.

Also note: `/usr/bin/time` is not installed in this image, so every make
invocation was passed `TIME=` and wall/RSS were measured externally. Without
the override the unmodified Makefile fails with
`/bin/bash: /usr/bin/time: No such file or directory`.

## Build results

Measured around each make invocation; peak RSS is the sampled RSS of the whole
process tree.

| stage | wall s | peak RSS MiB | notes |
|---|---:|---:|---|
| Verilator elaborate + codegen | 4.44 | 218 | 22 MB C++ in 18 files; Verilator reports 3.5 s / 187 MB internally |
| Verilator C++ `OPT_FAST=-O1` | 11.20 | 456 | clang 23, `-j2` |
| Verilator C++ `OPT_FAST=-O3` | 10.08 | 451 | same generated model, separate build dir |
| GSIM compiler (clang `-O3`) | 17.30 | 392 | 24 parser/source objects |
| GSIM FIRRTL to C++ (Rocket) | 7.28 | 1420 | 32 MB C++ in 24 files + 1 MB header; internal `Timer.main().total = 6317 ms` |
| GSIM emu `-O1` | 7.48 | 306 | 26 objects incl. generated model |
| GSIM emu `-O3` | 10.64 | 322 | second build dir incl. its own gsim compiler build (22.8 s total) |

No step reached the 30 min / 10 GB guard. Rocket is small enough that the
Verilator model is 22 MB of C++ and the GSIM model 32 MB; the earlier NPC
model was ~1.4 M ops, so these build numbers are not representative of NPC.

## Run results

Medians of 3 runs, each exactly 2,000,000 cycles. `sim` is the harness's own
interval (set after reset, before the loop); `wall` is the whole make
invocation including model construction, image mmap and make startup. `kc/s`
is `2e6 / sim`.

| config | sim s | kc/s | wall s | peak RSS MiB |
|---|---:|---:|---:|---:|
| Verilator -O1 | 17.453 | 114.6 | 18.340 | 281 |
| Verilator -O3 | 17.621 | 113.5 | 18.601 | 284 |
| GSIM -O1 | 2.273 | 879.9 | 5.526 | 88 |
| GSIM -O3 | 2.235 | 894.9 | 5.495 | 88 |

Per-run values:

| run | sim s | kc/s | wall s | RSS MiB |
|---|---:|---:|---:|---:|
| V-O1 r1 | 17.456 | 114.6 | 18.340 | 277 |
| V-O1 r2 | 17.453 | 114.6 | 18.356 | 281 |
| V-O1 r3 | 17.441 | 114.7 | 18.315 | 281 |
| V-O3 r1 | 17.621 | 113.5 | 18.601 | 284 |
| V-O3 r2 | 17.730 | 112.8 | 18.693 | 284 |
| V-O3 r3 | 17.591 | 113.7 | 18.535 | 284 |
| G-O1 r1 | 2.294 | 871.8 | 5.765 | 84 |
| G-O1 r2 | 2.268 | 881.8 | 5.526 | 88 |
| G-O1 r3 | 2.273 | 879.9 | 5.458 | 88 |
| G-O3 r1 | 2.230 | 896.9 | 5.472 | 88 |
| G-O3 r2 | 2.235 | 894.9 | 5.524 | 88 |
| G-O3 r3 | 2.245 | 890.9 | 5.495 | 88 |

The -O3 Verilator build is slightly slower than -O1 (code size/I-cache); this
is reproducible across the 3 runs.

### Active phase vs full window

MicroBench prints PASS before the 520,000-cycle checkpoint; the remaining
~1.48 M cycles are the program spinning after the test. Both sides report a
checkpoint at 520,000 cycles:

| config | 520 k cycles s | kc/s | 2 M cycles s | full/active |
|---|---:|---:|---:|---:|
| Verilator -O3 | 4.619 | 112.6 | 17.621 | 3.82x |
| GSIM -O3 | 0.808 | 643.6 | 2.235 | 2.77x |

Verilator's throughput is essentially flat, while GSIM is ~640 kc/s during
the real workload and ~1.0 Mc/s in the idle tail. Consequently the 2 M window
ratio (7.88x) overstates GSIM's advantage during actual work; the active-phase
ratio is 5.72x. Any EIR comparison on this design should report both.

## Functional equivalence

All 12 timed runs exited 0 with no assertion or hang and reported
`cycles 2000000 ... 100.00%`. `load program size: 0x6de8` (28,136 B) on both.

* `MicroBench PASS` and all ten per-test `* Passed.` lines appear on both sides.
* Both simulators print the design `$write` text on stderr, interleaved with
  the harness progress lines. Removing the progress lines yields 486 bytes of
  design output with sha256
  `59eafdabacf3b3f8802eb6d88b73a59de45dac52983b477f9d2815931844a8d4`
  on both sides (identical).
* `io_success` is useless for this design: the generated RTL contains
  `assign io_success = 1'h0;` (`TestHarness-rocket.sv:88645`). A patched
  harness confirmed it stays 0 for all 2 M cycles on both sides.
* Final memory contents match. A check harness (a copy of `emu.cpp`, not the
  timed binary) hashed all 32 Mi words / 256 MiB of
  `mem$srams$mem` after cycle 2,000,000:

  ```
  [check] mem_hash=6b13ad04cab28da5 at cycle 2000000
  ```

  identical for Verilator and GSIM. This is the bit-exact gate used for EIR
  below; it does not depend on `$write` support.

## EIR

Result: extraction, EIR build, grouping and codegen all succeed and the model
runs 2,000,000 cycles, **but the model is not functionally correct yet**: its
256 MiB memory array is never written, so the image executes without any
observable result. The wall time below is therefore an upper bound on an
inert-workload model, not a valid workload-equivalent EIR baseline.

### Front end

Two environment fixes were needed, neither touching the EIR code:

* `VERILATOR_ROOT=/usr/share/verilator` (the extractor appends `/bin/verilator_bin`;
  `/usr` points it at `/usr/include`, which lacks the waiver/std files).
* `PYTHONINTMAXSTRDIGITS=0`: this design has an initializer wider than 4300
  decimal digits and Python 3.14's `int`-to-string limit raises in
  `IRBuilder._collect_inits`.

```
VERILATOR_ROOT=/usr/share/verilator PYTHONINTMAXSTRDIGITS=0 \
  python3 ir/extract.py --verilator-json --top TestHarness \
    --out out/eir/rocket.ir.json --outdir /home/abc/p21-work/eir/vjson \
    ready-to-run/difftest/TestHarness-rocket.sv
```

| stage | wall s | peak RSS MiB | output |
|---|---:|---:|---|
| Verilator JSON + extract | 3.47 | 289 | 44 MB tree.json + 7.6 MB meta; 9.7 MB v1 IR |
| `gen.eir.build --policy cost` | 0.81 | 19 | 9.6 MB EIR |
| `gen.eir.group --cap 35 --cap-ops 128` | 0.83 | 15 | 967 groups, 19,865 cut edges |
| `gen.eir.codegen --cap 128 ... maskor` | 0.57 | 21 | 6.9 MB model.cpp (61,404 lines) + model.h |
| compile `clang++ -O1 -std=c++17` | 13.49 | 409 | 2.4 MB binary |

IR scale: 80,238 ops, 14,722 vars, 2,705 regs, 93 memories, 2 inputs
(`clock`, `reset`), 1 output. EIR: `F=86,487 M=20,838 (M_comb=18,042,
M_state=2,707), sinks=89`. Groups: 967, avg 21.55 nodes / 92.43 ops, max
35 / 128.

Unsupported: `async-reset` (2 `always @(posedge clock or posedge reset)`
blocks, the Rocket reset synchronizers), `partial lvalue SEL`, and one
`fwrite` op (all design `$write` output is dropped, so the MicroBench PASS
text is unavailable on this path).

### Model workarounds (work-dir only)

`gen.eir.codegen` emits a constructor that prints `unsupported: async-reset`
and calls `std::abort()`. To obtain a runtime number at all, the generated
model was patched in `/home/abc/p21-work/eir/model` only:

* the abort was commented out (the two async flops are reset synchronizers;
  they are modelled synchronously, and reset is held 10 cycles in the
  harness, so this should be equivalent for this run);
* two public diagnostics were added to `model.h`: `mem_ram()` (the flat
  32 Mi x 64 bit array) and `state_hash()` (the main register banks).

The compiler/codegen source was not modified.

### Harness and measurement

`bench/p21_rocket_main.cpp` mirrors `emu.cpp`: read the 28,136 B image,
memcpy it into `mem_ram()` at offset 0, hold reset 10 cycles, then step
2,000,000 cycles. Timed with the same `bench.lock`/`memguard.sh 6` and
`taskset -c 0` as the baselines.

| run | wall s | kc/s | peak RSS MiB | cycles |
|---|---:|---:|---:|---:|
| EIR -O1 | 36.467 | 54.8 | 280 | 2,000,000 |

Relative (wall, same 2 M window):

| comparison | EIR / reference | reference / EIR |
|---|---:|---:|
| vs Verilator -O3 (18.601 s) | 0.510x | 1.96x slower |
| vs Verilator -O1 (18.340 s) | 0.503x | 1.99x slower |
| vs GSIM -O3 (5.495 s) | 0.151x | 6.64x slower |
| vs GSIM -O1 (5.526 s) | 0.152x | 6.60x slower |

`-O3 -flto` was deliberately not attempted: the correctness gate failed
first, and optimizing an inert model would not produce a usable number.

### Correctness status and blocker

* Registers do change: `state_hash()` evolves from `49510d8036e0d31b`
  (0 cycles) through `0fda42564d34353d` (1), `7aa6777fde960030` (100),
  `a4304c0e2fd5a934` (1000) to `811ba25ad5d135ed` (2 M), so the model is
  executing, not frozen.
* Memory never changes: `mem_hash=3dc332d4a493db11` after 2 M cycles, which
  equals the hash of the freshly loaded image plus zero fill. Neither the
  alternate clock toggle (`--toggle-clock`) nor a 20-cycle reset changed it.
* Golden memory hash from Verilator and GSIM is
  `6b13ad04cab28da5` at the same cycle, so the EIR state is wrong.
* Most likely cause: the main 32 Mi x 64 memory write port uses a masked
  write, which the extractor reports as `partial lvalue SEL`; if those writes
  are dropped, the CPU can still fetch from the preloaded image and run, but
  every store disappears. `fwrite` being dropped hides the UART output too.
  The next work item is masked/partial memory writes plus async reset, not
  performance.

The number above is therefore reported as a measured upper bound, not as an
EIR result that can be compared to the gate. The EIR is slower than Verilator
even while doing no memory writes, so the Rocket EIR path needs the
correctness fixes before any performance conclusion.

## Reproduction

`bench/p21_baseline.sh` runs the whole matrix (builds plus 3 timed runs each)
with `TIME=`, the cycle defines, both locks and `-j2`. The check-harness patch
is in `bench/p21_check_harness.py`; it appends the `io_success` transition
print and the 256 MiB memory hash to a copy of `emu.cpp`.

Artifacts and full logs are in `/home/abc/p21-work/` (`veri`, `veri-o3`,
`gsim`, `gsim-o3`, `check`, `logs`).
