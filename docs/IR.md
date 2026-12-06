# GSIM-style SV IR, version 1

This is the frozen interface between the Verilator-frontend graph extractor
(G1) and the execution-model generator (G2). It is deliberately smaller than
any Verilator AST. A producer that cannot express a construct must emit an
`unsupported` op, not drop it.

## 1. File shape

```json
{
  "format": "gsim-sv-ir",
  "version": 1,
  "design": "riscv32e_npc_SimTop",
  "clock": "clock",
  "reset": "reset",
  "reset_active_high": true,
  "vars": [],
  "ops": [],
  "drivers": [],
  "outputs": [],
  "stats": {}
}
```

All ids are dense integers starting at 0. `ops` is topologically sorted: every
arg id is strictly less than the op id. `vars` and `drivers` are sorted by id.
Op ids and var ids are separate namespaces; an op id never implicitly refers
to a var with the same number. `dst`, `var`, `reg`, and `mem` are the only
places where a var id is used.

## 2. Variables

```json
{
  "id": 3,
  "name": "q",
  "width": 8,
  "signed": false,
  "kind": "reg",
  "top": true,
  "direction": "output",
  "init": "0",
  "reset": {"signal": 1, "value": "0", "active_high": true},
  "array": null
}
```

| field | meaning |
|---|---|
| `name` | unique flattened name; top-level names are the SV port names |
| `width` | bit width for scalar vars; element width for memories |
| `signed` | signedness of the declared var |
| `kind` | `input`, `output`, `wire`, `reg`, or `mem` |
| `top` | true only for a top-level port |
| `direction` | `input`, `output`, or `inout`; only for `top` |
| `init` | initial state as a decimal string; default `"0"` |
| `reset` | optional metadata, not required for correctness |
| `array` | for `mem`: `{"depth": 16777216}` |

Rules:

- `input` and `wire` are combinational. A `wire` and a combinational `output`
  must have exactly one driver op. A top input has no driver.
- `output` is a combinational top output. An output that is a register is
  declared `kind:"reg"` with `top:true` and `direction:"output"`.
- `reg` is state. It has exactly one `reg_next` op. Its value is read with a
  `var` op.
- `mem` is state. It is read with `mem_read` and written with `mem_write`.
- `clock` and `reset` are ordinary top `input` vars, but they are not part of
  the data graph. `design.clock` / `design.reset` name them.
- A `var` op may read only an `input` or a `reg`. Reads of combinational vars
  are expressed by the driver op id directly (SSA). This keeps activity
  propagation sound.

## 3. Operations

```json
{"id": 5, "op": "add", "width": 8, "signed": false,
 "args": [1, 2], "dst": 7, "loc": "tiny.sv:3"}
```

Common fields: `id`, `op`, `width`, `signed` (default false), `args` (op ids),
`dst` (var id or null), `loc` (optional debug string).

### 3.1 Sources and sinks

| op | args | extra | meaning |
|---|---|---|---|
| `const` | [] | `value` decimal string | constant; never active after init |
| `var` | [] | `var` | read an input/reg; active when its var changes |
| `reg_next` | [value] | `reg` | register next-state; evaluated, committed at end of step |
| `mem_read` | [addr] | `mem` | combinational array read; value = mem[addr] |
| `mem_write` | [addr, data, enable] | `mem` | sink; applied at end of step, in op-id order |
| `fwrite` | [] | `fd`, `format`, `fmt_args` | side effect; `fmt_args` are op ids |
| `display` | [] | `format`, `fmt_args` | side effect to stdout |
| `finish` | [] | | side effect; stop requested |
| `unsupported` | [] | `reason` | extraction gap; the model must refuse to run |

`reg_next` does not have `dst`. Its value is the next state. `mem_read`'s
`width` is the element width; the address is an element index.

### 3.2 Pure operations

| op | args | notes |
|---|---|---|
| `not`, `neg` | 1 | bitwise not, two's-complement negate, truncated to width |
| `and`, `or`, `xor` | 2 | bitwise |
| `add`, `sub`, `mul` | 2 | modulo 2^width |
| `div`, `mod` | 2 | signed iff `signed:true` |
| `shl` | 2 | `a << b`, result truncated |
| `shr` | 2 | logical right shift |
| `sar` | 2 | arithmetic right shift |
| `eq`, `ne` | 2 | result width 1 |
| `lt`, `le`, `gt`, `ge` | 2 | signed iff `signed:true`, result width 1 |
| `logand`, `logor` | 2 | boolean, result width 1 |
| `lognot` | 1 | boolean, result width 1 |
| `redand`, `redor`, `redxor` | 1 | reduction, result width 1 |
| `mux` | 3 | `[cond, then, else]`; cond is 1 bit |
| `concat` | N | args are MSB-first, as in `{a, b, c}` |
| `slice` | 1 | `lsb` field; result width is `width` |
| `sext`, `zext` | 1 | extend to `width` from the arg width |
| `replicate` | 1 | `count` field; concatenate arg `count` times |

All arithmetic is modulo 2^width. For width > 64 the generator may use a
multi-word representation; the semantic contract is still modulo 2^width.

## 4. Drivers and outputs

`drivers` is `[{"var": <var id>, "op": <op id>}]`. It contains one entry for
every `wire` and every combinational `output`. Register outputs have no driver;
the harness reads the register state. `outputs` is the list of var ids the
harness may read or write (top ports only). Internal vars may also be listed
for debugging, but the harness contract only guarantees top ports.

## 5. Execution semantics (normative)

At construction: all state is zero; all group activity is set.

`step()` is one full clock cycle and has three phases:

1. **Pre-edge settle.** Evaluate active groups in topological group order. A
   group is evaluated if its active bit is set; clear the bit first. All
   member ops evaluate, in op id order. Ops inside a group do not have
   individual active checks.
2. **Commit (the clock edge).** Apply the current next-state buffers, memory
   write buffers, and side-effect buffers. Then clear the group activity that
   was consumed. Registers whose value changed activate their readers.
3. **Post-edge settle.** Evaluate the groups activated by the commit, so the
   top-level outputs reflect the new register state. This is the value a
   Verilator `clock=1` `eval()` would expose.

After `step()` returns, every output is a post-edge value. This matters for
the NPC harness: `trap_valid` and the UART outputs are sampled after the edge.

### 5.1 Op evaluation

For each evaluated op:

- `const`: fixed value, never propagates.
- `var`: copy the current var value.
- pure op: compute from arg values, mask to width.
- `mem_read`: read the current memory contents.
- `reg_next`: set `reg_next_buf[reg] = value`.
- `mem_write`: set `mem_write_buf[op] = (enable ? (addr, data) : none)`.
- `fwrite` / `display`: set `side_effect_buf[op] = formatted bytes`.
- `finish`: set `finish_requested = true`.
- `unsupported`: abort with the reason.

If an op's result differs from its previous value, set the active bits of the
groups containing its successors. Successors inside the same group are already
covered. `const` has no activity.

The buffers are persistent per op. An op that is not evaluated keeps its
previous buffer, which is still the correct combinational value because none
of its inputs changed. This makes a held `mem_write` enable write every cycle
and a held `fwrite` condition fire every cycle, matching an `always @(posedge)`
with the same condition.

### 5.2 Commit

Commit registers from `reg_next_buf` in op-id order. If `value != reg`, write
`reg = value` and activate the `var` ops that read `reg`. If equal, no
activation.

Commit memory writes from `mem_write_buf` in op-id order. If any write to
memory `M` occurs, activate all `mem_read` ops of `M`. This conservative rule
preserves read-after-write visibility when the address is unchanged.

Emit the side-effect buffers (`fwrite` to its fd, `display` to stdout) in
op-id order. These are the effects of the edge that just occurred.

### 5.3 Input changes and reset

The harness sets inputs between `step()` calls. If the new value differs from
the current value, the setter activates the `var` ops that read that input.
The next `step()` pre-edge settle therefore sees the new inputs before the
edge, as a Verilator `clock=0` eval would.

`reset` is synchronous and is just an input. The harness holds it for the same
20 cycles as the NPC Verilator/GSIM harness. A reset that only changes
register state is handled by the normal mux in `reg_next` and the commit rule;
the optional `reset` metadata is for a future slow path, not required for
correctness.

Clock: `design.clock` is not part of the data graph. `step()` is one full
clock cycle: pre-edge settle, nonblocking commit, post-edge settle.

## 6. Activity and supernodes

The generator is free to group ops into supernodes. Grouping must preserve the
semantic contract above. A supernode has one active bit; evaluating it
evaluates all member ops. The recommended construction:

1. Build the op DAG. Exclude `const` from activity and size counts.
2. Hard-contract: outdeg=1 into successor, indeg=1 into predecessor, siblings
   with the same single predecessor; respect the size cap.
3. Topologically order groups; run the 1-D DP over contiguous groups with a
   size cap of 20-50 ops (default 35), minimizing cut edges.
4. Store one active bit per group, packed 8 bits per `uint8_t` word. On the
   fast path check `if (active[word])` before the per-group bits.

`unsupported` ops must make the generated model fail at startup, not silently
produce wrong results.

## 7. Side-effect enable (v1 limitation, decided for Stage 0)

v1 `fwrite`, `display`, and `finish` have no `enable` operand. A producer must
not emit a conditional host-side effect as an unconditional op. For the NPC M2
spike the host `$fwrite` UART print is dropped: the harness sets
`uart_print_enable=0` and observes the UART pin stream
(`uart_tx_valid` / `uart_tx_data`), so the UART checksum is unaffected.
Unconditional synthetic side effects (`tests/fixtures/side_effect.ir.json`)
remain supported. A future v2 may add `enable` as an op argument; that is out
of scope for Stage 0 and is recorded in `PROGRAM.md`.
