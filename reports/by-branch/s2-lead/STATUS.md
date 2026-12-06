# Stage 2 integration status

Updated: 2026-12-05. Branch `s2-lead` (worktree
`/home/abc/gsim-sv-proto-s2lead`). Base Stage 1 `f98969a` / docs `5a29f9c`.

## Result

**Gate 2 PASS with plain `-O3`: 5.924 s median, 2.15x Verilator.** Full NPC
correctness bit-identical (UART 513 B sha `0a299bbf...`, checksum
`201d82f4a3363350`, halt `0x80003aa6`, 1,510,403 cycles). A PGO build reaches
4.344 s (2.96x) but is reported separately as a build optimization.

Final EIR/model: M=9,324, F=126,536, C=23,092, 518 groups (g320), A=25,082,
G=195/104, `.text` 1,410,415 B, model 8.37 MB, RSS 136,436 KiB.

3-round A/B (`taskset -c 2`, same image):

| simulator | wall median s | speedup |
|---|---:|---:|
| Verilator | 12.765 | 1.00x |
| GSIM | 2.871 | 4.45x |
| Stage 2 prototype | **5.924** | **2.15x** |

Gate 1: EIR M 9,324 (<=12k PASS), 200k prefix PASS, C 23,092 (<30k PASS),
A 25,082 (<=3k FAIL). Fusion cut per-op cost ~8x, not active work; see report.

## Integration

Merged into `s2-lead`: E1 `f919d66`, E2 `f6b9511`, E3 `fef3b79`, E4 `4de4360`.
Stage 1 branches/worktrees untouched.

## Key artifacts

- `STAGE2-PROGRAM.md`, `docs/EIR.md`, `STAGE2-REPORT.md`
- `out/eir/npc.eir.json` (sha `6da3283d...`), `out/eir/npc.groups.g320.json`
  (sha `c152102b...`)
- `out/stage2/final/model_plain/` (source + stats), `npc_plain2` (plain),
  `npc_pgo` (PGO), `npc_plain2_pgo` (PGO dirty)
- `bench/results/stage2/final-stage2/` (official A/B, plain)
- `bench/results/stage2/final-ab/` (PGO A/B)
- `bench/results/stage2/final-ab-plain/` (manual plain A/B)

## Negative results (measured)

Small groups lose (g40 1.365 s vs g320 0.989 s prefix); low-F/high-M builders
lose (b2f2 1.43 s, none 1.57 s prefix); local CSE loses (1.12 s vs 1.05 s);
the old switch dirty commit loses (1.63 s prefix); compact per-class dirty is
the win (7.23 -> 5.92 s). PGO on dirty/chunk4 is 4.84 s, worse than PGO on
chunk8/non-dirty (4.33 s).

## Reproduce

See `STAGE2-REPORT.md` section 7. One command:

```sh
python3 bench/stage2.py --workspace . --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 \
    --codegen-arg=--dirty-regs --mode both --prefix-cycles 200000 \
    --rounds 3 --out bench/results/stage2/final-stage2
```
