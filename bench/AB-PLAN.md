# NPC A/B plan

Same image, same SimTop RTL, both `-O3`, no trace, no difftest, one run at a
time, `taskset` pinned. 3+ interleaved runs per point; report median and min.

## Configurations

1. `verilator`: existing direct-NPC binary. Reference checksum.
2. `gsim`: NPC GSIM build from G3's `/home/abc/npc-gsim-bench`.
3. `proto-off`: generated model, `--max-supernode 1` (one op per group, no
   gating). This isolates codegen + IR cost.
4. `proto-35`: generated model, `--max-supernode 35` (default).
5. `proto-20`, `proto-50`: supernode-size sensitivity.
6. `proto-35-pruned`: IR pruned to `keep_min.txt` before generation.

## Measurements

- wall median/min (s), user time;
- cycles, halt PC/code, UART byte hash;
- `.text` size (bytes);
- #groups, avg/max ops/group, cut edges;
- `GSIM_PROFILE` counters: groups_checked, groups_active, ops_evaluated;
- skip rate `1 - groups_active/groups_checked`;
- ops/cycle `ops_evaluated/cycles`.

## Correctness gate

A configuration is valid only if all of these match the Verilator reference:

- UART byte stream (program output);
- halt PC;
- halt code (GPR a0);
- cycle count.

Any mismatch invalidates the A/B. Do not report a speedup from an invalid
configuration.

## Decision

| median speedup vs Verilator | action |
|---|---|
| `> 2.0x` | continue toward an opt-in backend integration; write the architecture note |
| `1.2x - 2.0x` | explain the gap: group size/activity, wide ops, codegen, reset path; continue only if a concrete fix is identified |
| `< 1.2x` | stop; write the conclusion and keep the prototype/branches |

Report the `proto-off` vs `proto-35` delta separately: it is the gating gain;
the `proto-off` vs Verilator delta is the codegen/IR baseline cost.
