#!/usr/bin/env bash
# Build and run Verilator MT variants of the ysyx NPC without touching the
# existing single-thread binary.
#
#   bench/mt/verilator_mt.sh build 2 4 8
#   bench/mt/verilator_mt.sh run 1 2 4 8 [rounds]
#
# Builds are isolated by overriding NPC_OBJ_DIR and BIN_NPC on the make command
# line.  CONFIG_SIM_THREADS is a make override and is not part of the build
# signature, so without the path overrides the MT build would overwrite the
# single-thread object/binary directory.  NPROC_MAX=24 is required because the
# Makefile clamps SIM_THREADS to `nproc`, which is 3 under the build taskset.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
NPC=${NPC_REPO:-/home/abc/ysyx-workbench/npc}
OUT=$ROOT/out/mt/verilator
RES=$ROOT/bench/results/mt/verilator
BUILD_LOCK=/home/abc/gsim-probe/build.lock
BENCH_LOCK=/home/abc/gsim-probe/bench.lock
BUILD_CPUS=${VERILATOR_BUILD_CPUS:-3,4,5}
IMG=${NPC_IMAGE:-/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin}
MIN_FREE_GIB=6

mkdir -p "$OUT" "$RES"

hash_file=$(ls -t "$NPC"/build/generated/config_hash.mk 2>/dev/null | head -1)
sig_file="$NPC/build/generated/build_signature.mk"
CONFIG_HASH=$(sed -n 's/^CONFIG_HASH := //p' "$hash_file")
BUILD_SIG=$(sed -n 's/^BUILD_SIGNATURE := //p' "$sig_file")
BASE="$NPC/build/$CONFIG_HASH/$BUILD_SIG"
ORIG="$BASE/ysyx_26030103_npc"

bin_for() { echo "$OUT/t$1/npc_t$1"; }

cores_for() {
  if [ -n "${VERILATOR_CPUS:-}" ]; then
    echo "$VERILATOR_CPUS"
    return
  fi
  case "$1" in
    1) echo 3 ;;
    2) echo 3,4 ;;
    4) echo 3,4,5,8 ;;
    8) echo 3,4,5,8,9,10,11,12 ;;
    *) echo 3,4,5 ;;
  esac
}

check_free() {
  local avail
  avail=$(free -g | awk '/^Mem:/ {print $7}')
  if [ "${avail:-0}" -lt "$MIN_FREE_GIB" ]; then
    echo "abort: only ${avail} GiB available" >&2
    exit 3
  fi
}

wait_cores_idle() {
  local cores=$1 timeout=$2 waited=0 c busy load
  local -a list
  IFS=, read -ra list <<< "$cores"
  while :; do
    busy=0
    for c in "${list[@]}"; do
      load=$(ps -eo psr=,pcpu=,comm= | awk -v c="$c" '$1 == c && $2 > 5 {print $3; exit}')
      if [ -n "$load" ]; then
        echo "core $c busy: $load" >&2
        busy=1
      fi
    done
    [ "$busy" -eq 0 ] && return 0
    if [ "$waited" -ge "$timeout" ]; then
      return 1
    fi
    sleep 5
    waited=$((waited + 5))
  done
}

build_one() {
  local n=$1
  local dir="$OUT/t$n"
  local bin
  bin=$(bin_for "$n")
  check_free
  rm -rf "$dir"
  mkdir -p "$dir"
  if [ ! -x "$ORIG" ]; then
    echo "missing reference binary $ORIG" >&2
    exit 2
  fi
  local before after
  before=$(sha256sum "$ORIG" | cut -d' ' -f1)
  echo "build T=$n -> $bin" | tee "$RES/t$n.build.log"
  set +e
  flock "$BUILD_LOCK" taskset -c "$BUILD_CPUS" make -C "$NPC" -j2 \
    NPROC=2 NPROC_MAX=24 CONFIG_SIM_THREADS="$n" \
    NPC_OBJ_DIR="$dir/obj_dir_riscv32e_npc_SimTop" \
    BIN_NPC="$bin" "$bin" >> "$RES/t$n.build.log" 2>&1
  local rc=$?
  set -e
  after=$(sha256sum "$ORIG" | cut -d' ' -f1)
  if [ "$before" != "$after" ]; then
    echo "REFERENCE BINARY CHANGED: $ORIG" >&2
    exit 4
  fi
  if [ $rc -ne 0 ] || [ ! -x "$bin" ]; then
    echo "build T=$n FAILED rc=$rc (see $RES/t$n.build.log)" >&2
    exit $rc
  fi
  local vthreads mtasks
  vthreads=$(grep -m1 -oE -- '--threads [0-9]+' "$RES/t$n.build.log" || true)
  mtasks=$(grep -rhoE 'mtask[0-9]+' "$dir"/obj_dir_* 2>/dev/null |
    sed 's/mtask//' | sort -n | tail -1)
  {
    echo "binary=$bin"
    echo "sha256=$(sha256sum "$bin" | cut -d' ' -f1)"
    echo "text_bytes=$(size "$bin" | tail -1 | awk '{print $1}')"
    echo "config_hash=$CONFIG_HASH"
    echo "build_signature=$BUILD_SIG"
    echo "original_unchanged=$after"
    echo "verilator_threads=$vthreads"
    echo "max_mtask_index=${mtasks:-unknown}"
    echo "mtask_count=$(grep -rhoE "mtask[0-9]+" "$dir"/obj_dir_* 2>/dev/null | sort -u | wc -l)"
  } > "$RES/t$n.build.meta"
  if [ -n "$vthreads" ] && [ "$vthreads" != "--threads $n" ]; then
    echo "ERROR: requested --threads $n, log says $vthreads" >&2
    exit 5
  fi
  tail -3 "$RES/t$n.build.log"
}

run_one() {
  local n=$1
  local rounds=${2:-3}
  local bin dir cores
  bin=$(bin_for "$n")
  dir="$OUT/t$n"
  cores=$(cores_for "$n")
  if [ ! -x "$bin" ] && [ "$n" = "1" ] && [ -x "$ORIG" ]; then
    bin="$ORIG"
  fi
  check_free
  if [ ! -x "$bin" ]; then
    echo "missing $bin" >&2
    exit 2
  fi
  mkdir -p "$dir"
  : > "$RES/t$n.run.csv"
  echo "round,wall_s,user_s,sys_s,uart_sha256,uart_bytes,exit,cores" >> "$RES/t$n.run.csv"
  local i
  for i in $(seq 1 "$rounds"); do
    local rc
    while :; do
      if ! wait_cores_idle "$cores" 600; then
        echo "cores $cores stayed busy; aborting" >&2
        exit 6
      fi
      exec 9>"$BENCH_LOCK"
      flock -w 600 9
      if wait_cores_idle "$cores" 2; then
        break
      fi
      flock -u 9
      exec 9>&-
      sleep 2
    done
    set +e
    TIMEFORMAT='%R %U %S'
    { time taskset -c "$cores" "$bin" "$IMG" > "$dir/round$i.stdout" 2> "$dir/round$i.uart"; } 2> "$dir/round$i.time"
    rc=$?
    set -e
    flock -u 9
    exec 9>&-
    read -r wall user sys < "$dir/round$i.time"
    local sha bytes
    sha=$(sha256sum "$dir/round$i.uart" | cut -d' ' -f1)
    bytes=$(wc -c < "$dir/round$i.uart")
    echo "$i,$wall,$user,$sys,$sha,$bytes,$rc,$cores" >> "$RES/t$n.run.csv"
    echo "T=$n round=$i cores=$cores wall=$wall user=$user uart=$sha ($bytes B) rc=$rc"
  done
}

cmd=${1:-}
shift || true
case "$cmd" in
  build)
    for n in "$@"; do build_one "$n"; done
    ;;
  run)
    rounds=3
    if [ $# -gt 0 ] && [[ ${!#} =~ ^[0-9]+$ ]] && [ "$#" -gt 1 ]; then
      rounds=${!#}
      set -- "${@:1:$#-1}"
    fi
    for n in "$@"; do run_one "$n" "$rounds"; done
    ;;
  *)
    echo "usage: $0 build N... | run N... [rounds]" >&2
    exit 2
    ;;
esac
