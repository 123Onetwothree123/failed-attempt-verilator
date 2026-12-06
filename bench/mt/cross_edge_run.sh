#!/usr/bin/env bash
# Build and run the cross-slice edge microbenchmark on cores 3,4,5,8.
# Locks are taken build -> bench (never the reverse).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
BIN=$ROOT/out/mt/cross_edge_bench
RES=$ROOT/bench/results/mt/cross_edge
BUILD_LOCK=/home/abc/gsim-probe/build.lock
BENCH_LOCK=/home/abc/gsim-probe/bench.lock
mkdir -p "$RES"

exec 8>"$BUILD_LOCK"
flock 8
taskset -c 3,4 g++ -O3 -std=c++17 -pthread \
  "$ROOT/bench/mt/cross_edge_bench.cpp" -o "$BIN"

exec 9>"$BENCH_LOCK"
flock 9
{
  taskset -c 3,4,5,8 "$BIN" local 3
  taskset -c 3,4,5,8 "$BIN" pair 3,3
  taskset -c 3,4,5,8 "$BIN" pair 3,4
  taskset -c 3,4,5,8 "$BIN" four 3,4,5,8 44 spread
  taskset -c 3,4,5,8 "$BIN" four 3,4,5,8 44 hot
  taskset -c 3,4,5,8 "$BIN" four 3,4,5,8 10 spread
  taskset -c 3,4,5,8 "$BIN" four 3,4,5,8 100 spread
} > "$RES/raw.csv"
flock -u 9
flock -u 8
echo "wrote $RES/raw.csv"
