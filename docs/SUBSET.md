# Supported SV subset for the GSIM-style Stage 0 spike

Status: frozen for the Stage 0 spike. Owner: G4. Normative companion:
`docs/IR.md` in the lead repo (`/home/abc/gsim-sv-proto/docs/IR.md`).

This document defines what G1 may extract and G2 must execute. Anything outside
the subset must be rejected at extraction time with an `unsupported` op; it must
never be silently dropped or approximated. The subset is deliberately closed:
it is the intersection of what the Chisel NPC emits and what a 2-state,
single-clock, full-cycle model can execute exactly.

## 1. Execution model

- **Two states only.** Every bit is 0 or 1. Any X/Z value read from the source
  design is treated as 0. Verilator is built with `--x-assign 0 --x-initial 0`
  for the differential harness so both sides agree.
- **One clock.** `design.clock` is a single top-level input. Clock edges are
  not data. One `step()` is one complete cycle: combinational settle, then the
  nonblocking commit.
- **Synchronous reset.** Reset is an ordinary top-level input sampled on the
  clock edge. Reset is expressed as a mux in the register's next-state
  function. There is no asynchronous reset path.
- **All state starts at zero** unless a var carries an `init` string. Memories
  start zero-filled. This matches Verilator's 2-state zero initialisation.
- **Full cycle, no events.** The model does not schedule on individual signal
  edges. Every active group is evaluated in topological order each step.

## 2. Supported synthesizable constructs

### 2.1 Continuous assign and combinational logic

- `assign` to `wire` / `logic` (one driver per variable).
- `always_comb`, `always @*`.
- Blocking assignments inside combinational blocks, including several
  assignments to the same variable: the final assignment in program order wins.
  G1 must lower this to an SSA mux chain or an equivalent single driver.
- `function` / `task` calls that are fully inlined and side-effect free.

### 2.2 Sequential logic

- `always_ff @(posedge clock)` and `always @(posedge clock)`.
- Nonblocking assignments (`<=`) to registers and to static variable
  part-selects.
- Blocking assignments to automatic/local temporaries inside the same block.
  Blocking assignment to a flop target is outside the subset (Verilator warns
  `BLKSEQ`; the model would not have a defined old-value rule).
- `if` / `else if` / `else` inside sequential and combinational blocks.
- `case`, `casez`, `casex` with constant item expressions. `casez` `?` bits
  match either value; `casex` is accepted only because the 2-state model maps
  X to 0, and is lowered exactly like `casez` after that mapping.
- Case items are tested in source order and the **first** match wins. This is
  normative even when `casez` patterns overlap: `2'b1?` before `2'b11` must
  select the `2'b1?` arm for `2'b11`. A last-match or default-first lowering is
  a bug.

### 2.3 Operators

- Bitwise: `~`, `&`, `|`, `^`, `~^` / `^~`.
- Arithmetic: `+`, `-`, `*`, `/`, `%` with the IR `signed` flag deciding signed
  division and remainder. Division by zero is outside the subset (undefined in
  SV and in C++); the differential traces never divide by zero.
- Shifts: `<<`, `>>`, `<<<`, `>>>`. `>>` is logical; `>>>` is arithmetic.
- Comparisons: `==`, `!=`, `<`, `<=`, `>`, `>=`, `===`, `!==` (the last two
  collapse to `==` / `!=` in 2-state).
- Logical: `&&`, `||`, `!`.
- Reductions: `&`, `|`, `^`, `~&`, `~|`, `~^`.
- Selection: `cond ? a : b`.
- Concatenation `{a, b, ...}`, replication `{n{a}}`, constant bit/part selects
  `a[i]`, `a[hi:lo]`, and indexed part-selects `a[base +: width]` /
  `a[base -: width]` on the right-hand side, lowered to `shr` + `slice` when
  `base` is not constant.
- An indexed part-select on the left-hand side of an assignment (`q[base +: 4]`
  on the left) is **not** in the subset: the bit offset is dynamic and cannot be
  lowered to a static `reg_next` slice. G1 must emit `unsupported` with reason
  `dynamic-lvalue`. Constant lvalue part-selects such as `q[3:0] <= x` are
  supported.
- Signed/unsigned casts (`$signed`, `$unsigned`) that only change the IR
  `signed` flag.

### 2.4 State and memories

- Registers of any synthesizable width; widths above 64 use the generator's
  multi-word representation with the same modulo-2^width contract.
- Memories: one synchronous write port (`mem[addr] <= data` on the edge under
  an enable) and any number of combinational read ports
  (`assign x = mem[addr]`). Multiple writes to the same memory in one cycle are
  applied in IR op-id order; the last write to an address wins.
- A read and a write to the same address in the same cycle is the canonical
  ordering test: the edge samples the **old** contents (the read-before-write
  value), then the write commits and the post-edge settle makes the new
  contents visible to combinational reads in the same cycle.

### 2.5 Side effects

- `$fwrite(fd, "%c", ch)` to the UART file descriptor used by the NPC harness.
  Only `%c` is required for the spike. `$display` / `$write` are accepted as
  debug-only side effects and are not part of the comparison contract.
- `$finish` / `$stop` map to the IR `finish` op. The host decides what to do.
- The IR `fwrite` / `display` ops have no enable input. A side effect that is
  guarded by an `if` must therefore be emitted as `unsupported` with reason
  `fwrite-enable` until the schema gains an enable (or conditional emission)
  field. Treating a guarded `$fwrite` as unconditional is a correctness bug:
  it emits UART bytes on cycles where the RTL would not. This is a known
  schema gap for the NPC path; the lead owns the schema decision.

## 3. Normative semantics for the spike

The following is the exact contract G2 must implement. It mirrors
`docs/IR.md` section 5, with the points that have caused bugs made explicit.

### 3.1 Nonblocking old-value rule

A `<=` assignment reads the value of every register as it was at the start of
the step. Evaluation order inside the block does not change that. Concretely:

```systemverilog
q <= a + b;
r <= q + 1;   // reads the OLD q
```

must produce `r_next = q_old + 1`, not `q_next + 1`. Blocking temporaries are
different: a blocking assignment updates the temporary immediately, and later
statements in the same block see the new temporary.

### 3.2 End-of-cycle commit and post-edge settle

`reg_next` records a pending value. No register changes during evaluation.
After all groups have been evaluated, commit every pending register value in
op-id order, then commit memory writes in op-id order. A register whose next
value equals its current value produces no state change and no activation.
After the commit, re-evaluate combinational logic so every value reflects the
committed state. `step()` therefore returns post-edge values: a combinational
output is `f(register_state_after_commit, inputs)` and a register output is
`register_state_after_commit`. Side effects (`fwrite`, `display`, `finish`) run
only in the pre-edge pass and are not repeated by the post-edge settle.

### 3.3 Reset

Reset is synchronous and is not a special execution mode. The RTL reset mux is
part of `reg_next`. The host holds reset for the NPC's 20 cycles; the model
must behave correctly if reset is released at any cycle. The optional `reset`
metadata on a var is not required for correctness.

### 3.4 Initial settle

At construction all state is zero and all initial activity is set. The first
`step()` performs a pre-edge settle, the first commit, and a post-edge settle.
The host may call `step()` once before applying the trace; the differential
harness starts both Verilator and the IR model from zero state and applies the
same trace from the same cycle, so no extra settle is inserted on either side.

### 3.5 Memory ordering

Within one step a `mem_read` in the pre-edge pass sees the pre-step memory
contents. `mem_write` effects are deferred to the commit. If any write targets a
memory, all reads of that memory are activated for the next step (conservative
address-independent rule). After the commit, the post-edge settle re-evaluates
`mem_read`, so a combinational read in the same cycle as a write observes the
**new** contents, while a register that samples that read on the edge observes
the **old** contents. This is exactly the behaviour tested by
`tests/sv/mem_rw.sv`.

Addresses are assumed to be within the declared depth for every compared
cycle. The reference model returns 0 for an out-of-range read and ignores an
out-of-range write. Verilator does **not** behave that way: with an address port
wider than the array it kept entries beyond the declared depth (a 16-entry
`mem[0:15]` addressed with a 5-bit index returned the value written at index
16). Out-of-range accesses are therefore outside the Verilator differential
contract and must not appear in a compared trace. The generated C++ model must
still guard the store: the interpreter and the normative contract ignore an
out-of-range write instead of writing past the array.

### 3.6 X/Z mapping

Every unknown bit reads as 0. This applies to uninitialised state, out-of-range
array reads, and `casex`/`casez` wildcards. There is no X propagation and no
X-dependent control flow. Out-of-range reads are normative in the IR model but
are not compared against Verilator (see section 3.5).

### 3.7 Public / IO boundary

Only top-level ports listed in `outputs` are part of the host contract. Internal
variables may be present in the IR for debugging but the harness may not rely
on them. The clock and reset are ordinary input vars and are not data-graph
nodes.

### 3.8 No trace

The spike does not implement VPI, VCD/FST, `$dump*`, or any trace output.
`$display` is a debug convenience only. Timing checks, `#delay`, `$time`, and
event controls other than the single posedge clock are excluded.

## 4. Explicit non-goals

- Timing, delays, `#`, `$time`, `$stime`, realtime.
- DPI, DPI-C, external C/C++ models, `import "DPI-C"`.
- Four-state logic, X/Z propagation, `casex` X semantics beyond the 0 mapping.
- Asynchronous reset, negedge reset, multi-clock, generated clocks, clock
  dividers used as clocks.
- Multi-threaded simulation, partitions, `--threads`.
- Classes, mailboxes, semaphores, dynamic arrays, queues, associative arrays,
  strings as values.
- Assertions or coverage with side effects; `$assert`/SVA is debug-only and
  must not drive state.
- VPI, VCD/FST tracing, `$dumpfile`, `$dumpvars`.
- Force/release, `assign`/`deassign`, bidirectional `inout` data paths beyond
  a plain top-level port.
- Non-synthesizable initial blocks that depend on simulation time. A plain
  `initial` that assigns constants is folded into `init`.
- Latches (combinational `always` with an incomplete assignment). They are
  outside the subset even though Verilator can model them.

## 5. Known-unsupported list and required G1 output

When G1 meets one of these it must emit an `unsupported` op with a specific
`reason`, and G2 must refuse to run the model. It must not guess.

| Construct | `reason` string | Why unsupported |
|---|---|---|
| `always @(negedge ...)` | `negedge-clock` | only one posedge clock |
| any second clock / derived clock | `multi-clock` | single-clock model |
| `always_ff @(posedge clk or posedge rst)` | `async-reset` | synchronous reset only |
| `#delay`, `$time`, `$stime` | `timing` | no timing model |
| `import "DPI-C"` | `dpi` | no foreign calls |
| `class`, `mailbox`, `semaphore` | `class` | not synthesizable state |
| dynamic array / queue / associative array | `dynamic-storage` | fixed memories only |
| `initial` with `$readmemh`/`$readmemb` | `readmem` | image load is a host duty |
| `force` / `release` / `assign` / `deassign` | `force` | no procedural continuous assign |
| latch inferred from incomplete `always_comb` | `latch` | not in subset |
| division by a possibly-zero denominator | `div-by-zero` | undefined in SV and C++ |
| `$fwrite` with a format other than `%c` | `fwrite-format` | spike UART only uses `%c` |
| `$fwrite` / `$display` guarded by `if` / `case` | `fwrite-enable` | IR side effect has no enable |
| indexed part-select on an assignment target | `dynamic-lvalue` | only constant lvalue offsets |
| four-state test `===` on a net with X | `four-state` | 2-state mapping already applied |
| `inout` used as a data driver | `inout-driver` | top ports only |
| unsupported system task/function | `system-task:<name>` | not modelled |

`unsupported` is a hard failure: it is not a warning. A design containing one
must fail at model startup with the reason and the source location, before any
trace is compared.

## 6. Boundary with Verilator

The differential harness compiles the same SV with Verilator and compares the
top-level outputs every cycle. The comparison contract, checksums, and the
list of intentionally ignored text are in `docs/CORRECTNESS.md`.

Verilator is the oracle for the subset above, not for the non-goals. If
Verilator and the IR model disagree on a construct in this document, the SV
standard and the IR contract decide which side is wrong; the test stays failing
until the responsible side is fixed.
