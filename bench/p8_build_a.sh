#!/usr/bin/env bash
# P8-A: compiler build matrix on the frozen P7 model (model.cpp da14bec0...).
#
#   bench/p8_build_a.sh
#
# Builds under flock /home/abc/gsim-probe/build.lock on BUILD_CPUS (13,14).
# PGO profiles are trained on the first 200k cycles of the primary NPC image,
# so every PGO binary is workload-specific.  The image path can be overridden
# with P8_IMAGE.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
LOCK=/home/abc/gsim-probe/build.lock
CPU=${BUILD_CPUS:-13,14}
IMAGE=${P8_IMAGE:-/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin}
MODEL=${P8_MODEL:-$ROOT/out/p8/base}
OUT=${P8_OUT:-$ROOT/out/p8/a}
BIN=$OUT/bin
SRC="$MODEL/model.cpp $ROOT/bench/npc_main.cpp"
INC="-I $MODEL"
mkdir -p "$BIN" "$OUT/pgo/clang" "$OUT/pgo/gcc"

if [ ! -f "$MODEL/model.cpp" ]; then
  mkdir -p "$MODEL"
  flock "$LOCK" taskset -c "$CPU" python3 -m gen.eir.codegen \
    --eir "$ROOT/out/eir/npc.eir.json" \
    --groups "$ROOT/out/eir/npc.groups.g192.json" --cap 192 \
    --activation maskor --dirty-regs --lazy-pre --commit-changed \
    --out "$MODEL" > "$MODEL.stats.log"
fi
test "$(sha256sum "$MODEL/model.cpp" | cut -d' ' -f1)" = \
  da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398

cc_build() {  # name compiler flags...
  local name=$1 cxx=$2
  shift 2
  flock "$LOCK" taskset -c "$CPU" "$cxx" -O3 -std=c++17 "$@" \
    $INC $SRC -o "$BIN/$name"
  printf '%-18s %8d B .text\n' "$name" \
    "$(size -A "$BIN/$name" | awk '$1==".text"{print $2}')"
}

cc_build clang clang++
cc_build clang_lto clang++ -flto
cc_build clang_v3 clang++ -march=x86-64-v3
cc_build clang_lto_v3 clang++ -flto -march=x86-64-v3
cc_build clang_native clang++ -march=native
cc_build gcc_plain g++
cc_build gcc_v3 g++ -march=x86-64-v3
cc_build gcc_native g++ -march=native
cc_build gcc_v4 g++ -march=x86-64-v4

# clang PGO
CP=$OUT/pgo/clang
flock "$LOCK" taskset -c "$CPU" clang++ -O3 -std=c++17 \
  -fprofile-instr-generate="$CP/c.profraw" $INC $SRC -o "$BIN/pgogen"
flock /home/abc/gsim-probe/bench.lock taskset -c "$CPU" \
  "$BIN/pgogen" "$IMAGE" 200000 --uart-out "$CP/train.uart" > /dev/null 2>&1
llvm-profdata merge -o "$CP/c.profdata" "$CP/c.profraw"
cc_build clang_pgo clang++ -fprofile-instr-use="$CP/c.profdata"
cc_build clang_pgo_v3 clang++ -march=x86-64-v3 \
  -fprofile-instr-use="$CP/c.profdata"
cc_build clang_pgo_lto clang++ -flto -fprofile-instr-use="$CP/c.profdata"

# GCC PGO (the -o name must match the instrumented build so the gcda name
# resolves; copy each variant after the profile-use build).
GP=$OUT/pgo/gcc
flock "$LOCK" taskset -c "$CPU" g++ -O3 -std=c++17 \
  -fprofile-generate="$GP" $INC $SRC -o "$GP/npc_instr"
flock /home/abc/gsim-probe/bench.lock taskset -c "$CPU" \
  "$GP/npc_instr" "$IMAGE" 200000 --uart-out "$GP/train.uart" > /dev/null 2>&1
gcc_pgo() {  # name flags...
  local name=$1
  shift
  flock "$LOCK" taskset -c "$CPU" g++ -O3 -std=c++17 "$@" \
    -fprofile-use="$GP" -fprofile-correction $INC $SRC -o "$GP/npc_instr"
  cp "$GP/npc_instr" "$BIN/$name"
  printf '%-18s %8d B .text\n' "$name" \
    "$(size -A "$BIN/$name" | awk '$1==".text"{print $2}')"
}
gcc_pgo gcc_pgo
gcc_pgo gcc_pgo_v3 -march=x86-64-v3
gcc_pgo gcc_pgo_native -march=native
gcc_pgo gcc_pgo_lto -flto
