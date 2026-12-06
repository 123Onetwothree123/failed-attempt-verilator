#!/usr/bin/env bash
# Train an fdata profile for BOLT with perf and convert it with perf2bolt.
#
#   bench/p11_train.sh BINARY IMAGE OUTPREFIX [RUNS] [FREQ]
#
# The host has no hardware PMU/brstack, so this uses basic IP samples
# (perf2bolt -ba).  Multiple full runs are aggregated into one perf.data to
# get enough samples for stable block counts.  Run under bench.lock when the
# machine is shared.
set -euo pipefail

BIN=$1
IMAGE=$2
OUT=$3
RUNS=${4:-15}
FREQ=${5:-50000}
PERF=(perf)
if [ "$(id -u)" != 0 ]; then PERF=(sudo -n perf); fi

rm -f "$OUT.perf.data" "$OUT.fdata"
"${PERF[@]}" record -e cycles:u -F "$FREQ" -o "$OUT.perf.data" -- \
  bash -c 'bin=$1; image=$2; runs=$3
           for _ in $(seq 1 "$runs"); do
             "$bin" "$image" >/dev/null 2>&1 || true
           done' _ "$BIN" "$IMAGE" "$RUNS"
if [ "$(id -u)" != 0 ]; then
  sudo -n chown "$(id -u):$(id -g)" "$OUT.perf.data" 2>/dev/null || true
fi
perf2bolt "$BIN" -p "$OUT.perf.data" -o "$OUT.fdata" -ba --strict=0
