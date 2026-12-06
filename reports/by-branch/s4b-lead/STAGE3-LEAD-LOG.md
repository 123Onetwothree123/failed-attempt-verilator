# Stage 3 lead log

## P1 (`p1-profile`, `477677b`): NO-GO for sub-cone

- Correct per-node gating (seeds closed under producer/consumer edges, stack
  locals preserved): A 25,082 -> 20,619 ops/cycle, **17.8%** reduction, below
  the 20% gate. 62.1% of group entries evaluate all nodes (82% ops-weighted).
- The optimistic direct-seed bound (41.8%) is not implementable: a skipped
  producer leaves its stack local uninitialized, which does not boot.
- Correct measurement-only prototype: full NPC 11.017 s vs 6.096 s isolated
  baseline (**+80.7%**), prefix +62.5%, `.text` +25%.
- Phase split: pre 1.78%, commit 9.36%, post-edge settle **88.85%**.
- Skipped work is 95.3% cheap ops (mux/eq/and/slice/or/not/zext).
- Output liveness: 8 named output drivers = 5.47 ops/cycle = 0.022% of A.
- Default codegen is byte-identical to frozen Stage 2 (verified with `cmp`).
- P2 cancelled; `p2-subcone` stays at `793067e`.

## P3 (`p3-expr`, `c32f7b4`): negative, not merged

- Only candidate above 1% active ops was `slice(mux)` pushdown: A -8.44%
  (25,082 -> 22,965), source -14.7%, `.text` +2.83%, isolated 3-round A/B
  6.099 -> 6.347 s (**+4.07%**). Rejected.
- `zext/sext(slice)`, `mux` const/same-cond, `eq(x,const)`, const masks,
  differently-sized compares: 0 removable C++-visible ops, or < 1% active.
- Wide lanes: 61 wide nodes (55 at 65-128, 6 >128, max 1,017), < 1% of wall.
  GCC 16 C++ rejects `_BitInt`; no wide backend change.
- **Implication: A is not a wall proxy.** Removing 8.44% of A made the model
  slower because the removed ops were already contracted and `.text` grew.

## P4 (`p4-build`, `ea64f85`): build/layout is a minor lever

- Isolated core 5, 3-round A/B: `-O3` 6.114 s (2.137x), `-fno-plt` 6.215
  (-0.68%), `-flto` 6.092 (+0.34%, noise).
- The earlier 15-config screen was contended (`wall ~= 2 x user`); absolute
  walls invalid, ratios only. Screen ceiling ~2.3x, not close to Gate A.
- Gate build: portable plain `-O3`. PGO remains an appendix (Stage 2: 4.344 s,
  2.96x).

## Final gate (isolated core 2, 3-round interleaved A/B)

`bench/results/stage3/gate/O3/`:

| simulator | median s | min/max s | vs Verilator | cycles |
|---|---:|---|---:|---:|
| Verilator | 13.098 | 12.999/13.270 | 1.00x | 1,510,403 |
| GSIM | 2.973 | 2.941/2.997 | 4.41x | 1,510,403 |
| Stage 2 frozen plain | **6.144** | 6.067/6.157 | **2.132x** | 1,510,403 |

Golden checks PASS (prefix 80 B `1d40202d...`; full 513 B `0a299bbf...`,
checksum `201d82f4a3363350`, halt `0x80003aa6`, code 0). `.text` 1,410,415 B,
RSS 136,468 KiB.

Gate A (`<=4.5 s`), Gate B (`<=3.5 s`) and stretch (`<=2.9 s`) are **not
met**. The host is ~3-4% slower than at Stage 2 across all three simulators,
so the ratio (2.132x vs 2.15x) is the stable result. No Stage 3 candidate
beats the frozen Stage 2 model; the final report is `STAGE3-REPORT.md`.
