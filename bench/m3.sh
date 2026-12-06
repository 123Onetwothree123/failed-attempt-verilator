#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${IMAGE:-/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin}"
VERILATOR_BIN="${VERILATOR_BIN:-/home/abc/ysyx-workbench/npc/build/2390146dbcae3f23617931c5a8489f5555c2a382b1572a5efdd1aad59ff86969/0fc5d1b93d3c840088647a593c4db0ccac37e79a8723a681f97bb5a8d674e991/ysyx_26030103_npc}"
GSIM_BIN="${GSIM_BIN:-/home/abc/npc-gsim-bench/npc/build/0650165e4f68385655df3c6d7219a0decd1d10619f74aabcf9276c63cab9b51b/623860e501fffcb05485c6bc8ffe465aafcef5b0e85eea5dd67c04dd426a0b85/gsim}"
PROTO="${PROTO:-$ROOT/out/m2/npc_proto}"
MODEL_DIR="${MODEL_DIR:-$ROOT/out/m2/model}"
RUNS="${RUNS:-3}"
CPUS="${CPUS:-2}"

if [ ! -x "$PROTO" ]; then
  echo "missing prototype: $PROTO" >&2
  exit 2
fi
avail="$(free -g | awk '/^Mem:/ {print $7}')"
if [ "$avail" -lt 6 ]; then
  echo "available memory ${avail}G < 6G" >&2
  exit 2
fi

cd "$ROOT"
python3 bench/run_ab.py \
  --image "$IMAGE" \
  --baseline "$VERILATOR_BIN {image}" \
  --gsim "$GSIM_BIN {image}" \
  --prototype "$PROTO {image}" \
  --runs "$RUNS" --cpus "$CPUS" \
  --sim-exe "verilator=$VERILATOR_BIN" \
  --sim-exe "gsim=$GSIM_BIN" \
  --sim-exe "prototype=$PROTO" \
  --model-dir "prototype=$MODEL_DIR" \
  --out-dir "$ROOT/bench/results/ab-proto" \
  "$@"
