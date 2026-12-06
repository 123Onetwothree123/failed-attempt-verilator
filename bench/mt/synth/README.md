# Synthetic independent-bank MT benchmark

The design is `--banks` independent clocked cones, one group per bank, and no
cross-bank value edges.  It measures the MT execution model itself: the only
shared state is the barrier/commit machinery, so scaling is limited by the
per-cycle synchronization floor rather than by a design's dependency graph.

| file | purpose |
|---|---|
| `gen_synth.py` | emit `synth.eir.json`, `synth.groups.json`, `owner_tN.json` |
| `synth_main.cpp` | port-ABI driver: 100k steps, every-64 output XOR, optional per-cycle FNV stream |
| `run.py` | build under `build.lock`, verify bit-identical outputs, time 3 interleaved rounds under `bench.lock` |

From the worktree root:

```sh
python3 bench/mt/synth/run.py
python3 bench/mt/synth/run.py --group-ops 192 \
    --out-dir out/mt/synth_g192 \
    --results-dir bench/results/mt/synth/g192
python3 bench/mt/synth/run.py --levels 1536 \
    --out-dir out/mt/synth1536 \
    --results-dir bench/results/mt/synth/levels1536
```

`--group-ops 0` (default) puts a whole bank in one group; a positive value caps
group ops but never crosses a bank boundary (the g192 shape).  Every grouping
keeps whole banks on one slice.

`run.py` refuses to start with less than 6 GB available, builds on cores
`3,4,5`, and times on `3` / `3,4` / `3,4,5,8` /
`3,4,5,8,9,10,11,12` for T=1/2/4/8.  `GSIM_MT_PIN` pins worker `q` to the
`q`-th allocated core; without it T=8 has a bimodal wall as the scheduler
migrates workers.  Results are written to `bench/results/mt/synth/` and the
analysis to `SYNTH-MT.md`.
