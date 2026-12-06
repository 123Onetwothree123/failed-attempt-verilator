# Differential harness

This directory owns the Stage 0 semantics checks for the GSIM-style SV
backend. It compares small SV modules against Verilator on a deterministic
input trace. The normative subset is `docs/SUBSET.md`; the comparison contract
is `docs/CORRECTNESS.md`.

## Layout

| Path | Meaning |
|---|---|
| `cases/*.json` | per-case metadata: SV file, reset length, compared outputs, trace vectors |
| `fixtures/*.ir.json` | checked-in gsim-sv-ir v1 fixtures for every SV case |
| `make_fixtures.py` | regenerates `fixtures/` |
| `irs.py` | reference IR interpreter (pre-edge settle, commit, post-edge settle) |
| `run_diff.py` | Verilator vs IR differential runner |
| `selftest.py` | mutates fixtures and proves the runner detects the bugs it guards |
| `g1_extract.py` | runs an external G1 extractor for one case under the build lock |
| `g2_build.py` | builds a G2 model plus `trace_main.cpp` into a trace executable |
| `trace_main.cpp` | trace driver for the G2 `gsim_port_*` C ABI |
| `check_npc.py` | Verilator-vs-prototype NPC checker (UART, halt PC, halt code, cycles) |
| `check_unsupported.py` | requires G1 to reject constructs outside the subset |

## Quick start

```sh
python3 tests/diff/run_diff.py --no-g1-g2
python3 tests/diff/selftest.py
python3 tests/diff/check_npc.py --self-test
python3 tests/diff/check_unsupported.py
```

Do not wrap `run_diff.py` in `flock`: it locks each Verilator build itself, so
an outer lock deadlocks.

`--no-g1-g2` is the fixture-only mode. It compiles each SV case with
Verilator and compares the checked-in IR fixture, so it works before G1 and G2
land. Without the flag the runner needs:

```sh
export G4_G1_EXTRACTOR=<path to ir/extract.py>
export G4_G2_PKG=<path to the G2 repo>
export G4_G1_CMD='python3 tests/diff/g1_extract.py --sv {sv} --ir {ir} --top {top}'
export G4_G2_CMD='python3 tests/diff/g2_build.py --ir {ir} --out {work}/g2 --model {model} --compare {compare}'
python3 tests/diff/run_diff.py
```

The G2 executable must accept the trace file as `argv[1]` and print
`cycle name=value ...` lines with sorted names. `g2_build.py` requires the G2
codegen to expose the `gsim_port_*` C ABI; it reports an error if only the
older class-only header is present.

`check_unsupported.py` uses `G4_G1_EXTRACTOR` (default: the live G1 worktree)
and checks that `tests/unsupported/` designs produce the documented
`unsupported` reason.

## NPC checker

The checker has no dependency on the runner implementation. It accepts either
captured logs or commands:

```sh
python3 tests/diff/check_npc.py \
  --verilator-cmd '<baseline command>' \
  --proto-cmd '<prototype command>' \
  --image <image.bin>
```

For the Verilator path, program UART is on stderr and the trap/stats line is on
stdout. For the prototype harness, UART and the trap line are on stdout. These
are the defaults; override with `--verilator-uart-stream` /
`--proto-uart-stream` (`stdout`, `stderr`, or `auto`), or pass raw bytes with
`--verilator-uart` / `--proto-uart`.

G3 run artifacts are consumed directly:

```sh
python3 tests/diff/check_npc.py \
  --verilator-run bench/results/ab-final/results.json \
  --proto-run bench/results/ab-final/results.json
```

For an A/B result the defaults select `candidates.baseline` and
`candidates.gsim`; override with `--verilator-candidate` / `--proto-candidate`.
Repeated runs inside one document must agree.

## Resource rules

Every Verilator build runs under `flock /home/abc/gsim-probe/build.lock` with
`-j2`. The harness checks `free -g` and stops below 6 GB available. Build
products live under `build/diff/<case>` and are removed unless `--keep`.
