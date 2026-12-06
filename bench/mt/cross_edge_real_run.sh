#!/usr/bin/env bash
# Build and run the real-layout cross-slice edge benchmark.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
BIN=$ROOT/out/mt/cross_edge_real
RES=$ROOT/bench/results/mt/cross_edge
SCHED=$RES/schedule.bin
BUILD_LOCK=/home/abc/gsim-probe/build.lock
BENCH_LOCK=/home/abc/gsim-probe/bench.lock
mkdir -p "$RES"
if [ ! -f "$SCHED" ]; then
  echo "missing $SCHED; run cross_edge_prepare.py first" >&2
  exit 2
fi

exec 8>"$BUILD_LOCK"
flock 8
taskset -c 3,4 g++ -O3 -std=c++17 -pthread \
  "$ROOT/bench/mt/cross_edge_real.cpp" -o "$BIN"

exec 9>"$BENCH_LOCK"
flock 9
for waited in 0 5 10 15 20 25 30 35 40 45 50 55 60; do
  busy=$(ps -eo psr=,pcpu=,comm= | awk '$1==3||$1==4||$1==5||$1==8 {if ($2>5) print $3; exit}')
  [ -z "$busy" ] && break
  echo "core busy: $busy; wait" >&2
  sleep 5
done
{
  for mode in barrier drain total; do
    taskset -c 3,4,5,8 "$BIN" "$SCHED" "$mode" 3,4,5,8
  done
} > "$RES/real_raw.csv"
flock -u 9
flock -u 8
echo "wrote $RES/real_raw.csv"
