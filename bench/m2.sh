#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
G1_IR="${G1_IR:-/home/abc/gsim-sv-proto-g1/out/npc.ir.json}"
IMAGE="${IMAGE:-/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin}"
WORK="${WORK:-$ROOT/out/m2}"
CAP="${CAP:-35}"
KEEP="${KEEP:-$ROOT/bench/keep_min.txt}"

if [ ! -f "$G1_IR" ]; then
  echo "missing G1 IR: $G1_IR" >&2
  exit 2
fi
avail="$(free -g | awk '/^Mem:/ {print $7}')"
if [ "$avail" -lt 6 ]; then
  echo "available memory ${avail}G < 6G" >&2
  exit 2
fi

mkdir -p "$WORK"
cd "$ROOT"

python3 bench/prune_ir.py "$G1_IR" --keep "$(cat "$KEEP")" \
  --out "$WORK/npc.ir.json" --zero-undriven --drop-side-effects

python3 -m gen.codegen --ir "$WORK/npc.ir.json" --out "$WORK/model" \
  --max-supernode "$CAP"

g++ -O3 -std=c++17 -I"$WORK/model" "$WORK/model/model.cpp" \
  bench/npc_main.cpp -o "$WORK/npc_proto"

"$WORK/npc_proto" "$IMAGE" --uart-out "$WORK/uart.bin" \
  >"$WORK/stdout.log" 2>"$WORK/stderr.log"

python3 tests/diff/check_npc.py \
  --verilator-stdout "$ROOT/bench/results/ab-final/round-01/baseline/baseline_run1/stdout.raw" \
  --verilator-stderr "$ROOT/bench/results/ab-final/round-01/baseline/baseline_run1/stderr.raw" \
  --proto-stdout "$WORK/stdout.log" \
  --proto-stderr "$WORK/stderr.log" \
  --proto-uart "$WORK/uart.bin" \
  --verilator-uart-stream stderr

echo "M2 artifacts in $WORK"
