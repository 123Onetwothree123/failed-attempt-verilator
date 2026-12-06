# GSIM-style execution model: codegen and ABI

This document describes the generator in `gen/`, the C++ model it emits, and
how to reproduce the M1 synthetic off/on results.

## Pipeline

```
IR JSON ──> gen/group.py ──> supernode partition ──> gen/codegen.py ──> model.h/model.cpp
                    │
                    └── gen/interp.py is the reference oracle
```

`gen/ir.py` loads and validates the frozen schema in `docs/IR.md`.
`gen/interp.py` is the normative three-phase interpreter.
`gen/group.py` builds the op DAG, hard-contracts outdeg=1 / indeg=1 /
same-predecessor sibling groups under `--max-supernode`, topologically orders
the coarse groups, and runs a prefix DP over contiguous groups that minimizes
cut edges.

## Generating a model

```sh
python3 -m gen.codegen --ir tests/fixtures/alu.ir.json --out /tmp/model
# optional:
#   --max-supernode N   default 35, supports 20-50; 1 disables grouping
#   --profile           emit compile-time counters
```

The generator writes `model.h`, `model.cpp`, and `stats.json` (group count,
average/max ops, cut edges, size histogram).

Compile with C++17:

```sh
g++ -O3 -std=c++17 -I /tmp/model /tmp/model/model.cpp my_driver.cpp -o my_driver
```

## Public ABI

```cpp
class GsimModel {
 public:
  GsimModel();
  void step();
  uint64_t cycle() const;
  bool finished() const;

  // width <= 64, one pair per top-level input
  void set_<name>(uint64_t v);
  uint64_t get_<name>() const;
  uint64_t get_<name>() const;   // width <= 64 top-level output

  // width > 64, little-endian 64-bit lanes
  void set_<name>(const std::array<uint64_t, GSIM_LANES>& v);
  std::array<uint64_t, GSIM_LANES> get_<name>() const;
};
```

Values up to 64 bits use `uint64_t`, 65..128 bits use `unsigned __int128`,
and wider values use a fixed-lane `GsimWide` whose `GSIM_LANES` is
`ceil(max_width/64)`. Every result is masked to its IR width; signed
compare/div/rem sign-extend from the operand width.

`step()` performs one full clock cycle with three phases:

1. pre-edge settle: evaluate active supernodes in topological order;
2. commit the clock edge: apply `reg_next`, `mem_write`, and side-effect
   buffers, then activate register / memory readers whose values changed;
3. post-edge settle: evaluate the groups activated by the commit.

After `step()` returns every output is a post-edge value, matching a Verilator
`clock=1` `eval()`. `trap_valid`-style pulse outputs and UART outputs must be
sampled after `step()`.

`finished()` reflects a `finish` op seen by the model. It does not stop the
model; the harness decides whether to stop calling `step()`.

### Port name mapping

A top port's C++ identifier is derived from its IR `name`:

- `[A-Za-z0-9_]` is kept, every other character becomes `_`;
- a leading digit is prefixed with `_`;
- a C++ keyword is prefixed with `v_`;
- collisions are resolved by appending `_1`, `_2`, ... in `outputs` order.

`outputs` order defines the accessor order. A port wider than 64 bits uses the
`std::array<uint64_t, GSIM_LANES>` accessors; only `ceil(width/64)` lanes are
meaningful and the upper lanes are zero.

### Harness helpers

For drivers that cannot know port names at compile time, the generated model
also exposes:

```cpp
int gsim_port_count();
const char* gsim_port_name(int i);
bool gsim_port_is_input(int i);
int gsim_port_lane_count(int i);       // ceil(width/64), >= 1
uint64_t gsim_port_get_lane(const GsimModel& m, int i, int lane);
void gsim_port_set_lanes(GsimModel& m, int i, const uint64_t* lanes, int n);
uint64_t gsim_port_get(const GsimModel& m, int i);  // low 64-bit word
void gsim_port_set(GsimModel& m, int i, uint64_t v); // low 64-bit word
```

Ports are listed in `outputs` order. `gen/synth_main.cpp` uses the lane helpers
to drive a textual plan (`setx <name> <lane0> <lane1> ...`, `step [n]`,
`print`). The low-word `gsim_port_get` / `gsim_port_set` pair is what the G4
trace driver uses.

## Mapping from IR to the model

- Values with readers outside their supernode, plus top-output drivers, become
  fields of the value's width class; other values are supernode locals.
- A supernode has one active bit. Bits are packed 8 per `uint8_t` word; the
  fast path is `if (active_[w]) { uint8_t f = active_[w]; active_[w] = 0; ... }`.
  Groups are topologically ordered, so a successor is always in a later group,
  hence a later or equal bit.
- A field whose value changes sets the active bits of successor supernodes.
  Group-local values are not compared.
- `reg_next` writes a persistent per-register next-state buffer; commit compares
  old and new and activates the `var` ops that read the register.
- `mem_read` reads a `std::vector` of the memory's width class; `mem_write`
  writes a persistent per-op enable/address/data buffer; commit applies writes
  in op-id order and activates every `mem_read` of the written memory.
- `fwrite` / `display` compute into a persistent per-op string buffer; commit
  emits it. An `fwrite` `enable` op gates the buffer. `fd == 2` goes to stderr,
  everything else to stdout.
- `unsupported` makes the constructor print the reason and `abort()`. An op
  that consumes an unsupported value is generated against a zero literal so
  codegen still succeeds, but construction still aborts with the G1 reason.

## Profile counters

With `--profile`, `step()` maintains and exposes:

```cpp
uint64_t profile_groups_checked() const;  // groups in visited active words
uint64_t profile_groups_active() const;   // groups whose bit was set
uint64_t profile_ops_evaluated() const;   // member op evaluations
```

`gen/run_synth.py --profile` prints these counters after the trace.

## Differential tests (M1)

```sh
python3 tests/run_all.py
```

Runs every fixture in `tests/fixtures/` with `--max-supernode 1` (off) and 35
(on), compares the generated model against `gen/interp.py` cycle by cycle, runs
the dormant-branch fixture with a 20-cycle input hold (and `--profile`), and
checks that `tests/unsupported.ir.json` and `tests/unsupported_ref.ir.json`
abort at construction with the G1 reason.

Per-fixture manual run:

```sh
python3 gen/run_synth.py --ir tests/fixtures/mem.ir.json --cycles 40
python3 gen/run_synth.py --ir tests/fixtures/mem.ir.json --max-supernode 1
python3 gen/run_synth.py --ir tests/fixtures/dormant.ir.json --hold 20 \
    --cycles 80 --profile
```

## Fixtures

| fixture | covers |
|---|---|
| `simple.ir.json` | lead-owned smoke: mux, add, reg, sync reset |
| `alu.ir.json` | add/xor/mux, gated select |
| `reg_reset.ir.json` | register, synchronous reset mux, registered output |
| `mem.ir.json` | memory write/read, two read ports, out-of-range addresses |
| `signed.ir.json` | signed compare, signed div/mod, arithmetic shift |
| `bits.ir.json` | slice, shl/shr/sar, concat, zext/sext, replicate |
| `dormant.ir.json` | long-dormant gated branch, activity propagation |
| `side_effect.ir.json` | `%c` display, `%x` fwrite to fd 2, `finish` |
| `wide_65.ir.json` | 65-bit add/sub/bitwise/shift/sar/mux/concat/slice/compare/mul/reg/mem |
| `wide_71.ir.json` | same at 71 bits |
| `wide_128.ir.json` | same at 128 bits (u128 path) plus wide concat/replicate |
| `wide_129.ir.json` | same at 129 bits (fixed-lane path) |
| `wide_1017.ir.json` | same at 1017 bits (16 lanes) |

## Limitations

- All pure IR ops (add/sub/mul/div/mod/bitwise/shift/sar/compare/logical/
  reduction/mux/concat/slice/sext/zext/replicate) support widths above 64.
- An `fwrite`/`display` format argument wider than 64 bits is rejected at
  construction (G1 only emits `%c` with an 8-bit argument today).
- A `mem_read`/`mem_write` address wider than 64 bits is rejected at
  construction.
- `unsupported` ops are never silently truncated: construction aborts and
  prints every reason.
- Only the top ports listed in `outputs` get accessors.
