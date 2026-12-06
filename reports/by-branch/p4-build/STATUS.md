# Stage 3 P4 build/layout status

Updated: 2026-12-05. Worktree `/home/abc/gsim-sv-proto-p4`, branch `p4-build`
(from master `793067e`). Owner: P4 worker (build/layout only).

## State

Revised scope per lead update (`s3-lead` `6b9fece`): the broad flag sweep was
stopped; build/layout is a minor lever. Delivered the shared gate harness,
re-tested only `-O3`, `-fno-plt`, `-flto` under isolation, and retained the
earlier screen as ratios with a contention caveat. PGO and static layout hints
are appendix/prepared only; no gate claim. `gen/eir/codegen.py` is unmodified.

## Isolated measured numbers (core 5, 3-round interleaved A/B)

Frozen model: `out/stage3/base` (chunk 4, `--dirty-regs`, CSE off, g320; EIR
sha `6da3283d...`, groups sha `c152102b...`). All three builds: 200k prefix
exact (80 B sha `1d40202d...`), full image correct (513 B sha `0a299bbf...`,
checksum `201d82f4a3363350`, halt PC `0x80003aa6`, code 0, 1,510,403 cycles),
A/B uncontended on the first attempt (`wall/user ≈ 1.01`).

| config | flags | wall median s | min/max s | x Verilator | vs O3 | .text B | RSS KiB | compile CPU s |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| O3 | `-O3 -std=c++17` | 6.114 | 6.091/6.140 | 2.137x | — | 1,410,415 | 136,404 | 59.6 |
| noplt | `-O3 -std=c++17 -fno-plt` | 6.215 | 6.199/6.245 | 2.122x | -0.68% | 1,410,559 | 136,468 | 58.4 |
| LTO | `-O3 -std=c++17 -flto` | 6.092 | 6.038/6.096 | 2.144x | +0.34% | 1,396,630 | 136,452 | 55.1 |

Recommendation: gate build stays portable plain `-O3 -std=c++17`. Neither
`-fno-plt` nor `-flto` clears the 2% bar; `-march=native` is not portable;
PGO is workload-specific and appendix-only.

## Contended screen (ratios only, not absolute wall)

15 configs in `bench/results/stage3/p4/screen-plain/`. Many ran while P1/P3
held the shared lock (`wall ≈ 2 x user`); absolute wall is invalid there, ratios
to the interleaved Verilator run are retained. The screen's `-fno-plt` 2.30x did
not survive isolation (2.122x, 0.68% slower). Full table in `P4-BUILD.md`.

## Commands

```sh
cd /home/abc/gsim-sv-proto-p4

# frozen inputs
sha256sum out/eir/npc.eir.json            # 6da3283d...
sha256sum out/eir/npc.groups.g320.json    # c152102b...
python3 -m gen.eir.codegen --eir out/eir/npc.eir.json \
    --groups out/eir/npc.groups.g320.json --cap 320 --out out/stage3/base \
    --dirty-regs

# authoritative isolated re-tests (core 5, contention-guarded)
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-isolated.json --rounds 3 --baseline O3 \
    --cpu 5 --out-root bench/results/stage3/p4/isolated

# contended ratio screen
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-plain.json --rounds 1 --baseline O3 \
    --out-root bench/results/stage3/p4/screen-plain

# PGO appendix (not run in this pass; supported by the same harness)
python3 bench/build_matrix.py --model out/stage3/base \
    --configs bench/configs/p4-pgo-c4.json --rounds 3 --baseline pgo-c4 \
    --cpu 5 --out-root bench/results/stage3/p4/pgo-c4
```

## Artifacts

- Harness: `bench/build_matrix.py` (usage in module docstring). Builds are
  pinned to `--cpu`, every step uses the shared `flock`, A/Bs wait for a quiet
  host, and any run with `wall/user >= 1.15` is re-run; contended results fail
  the `ab.isolated` check. Binaries/PGO profiles go to the git-ignored work
  root (`out/stage3/build_matrix/`).
- Isolated: `bench/results/stage3/p4/isolated/{O3,noplt,LTO}/`
  (`results.json`, `report.md`, `ab/round-*`, logs).
- Screen: `bench/results/stage3/p4/screen-plain/<config>/`.
- Configs: `bench/configs/p4-{plain,isolated,pgo-c4,pgo-c8}.json`.
- Layout hints (prepared, not applied/measured):
  `patches/0001-stage3-layout-hints.patch`.
- Report: `P4-BUILD.md`.

## Next steps

1. When the lead asks, validate the merged P1/P2/P3 candidate with
   `bench/configs/p4-isolated.json` on the gate machine/core; keep plain `-O3`.
2. Optional fresh PGO appendix under isolation (`p4-pgo-c4.json`, and a chunk-8
   model regenerated with `--settle-chunk 8`).
3. Optional measurement of the prepared layout-hint patch as a plain candidate.
