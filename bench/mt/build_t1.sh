#!/usr/bin/env bash
# Build the frozen T=1 reference: Stage 4b maskor + g192 groups, plain -O3.
#
#   bench/mt/build_t1.sh                 # clang++ (Gate baseline, P7 flags)
#   CXX=g++ bench/mt/build_t1.sh         # g++ cross-check
#   CXX=g++ T1_SKIP_CODEGEN=1 bench/mt/build_t1.sh
#
# clang writes out/mt/npc_t1 and bench/results/mt/t1.build.meta; gcc writes
# out/mt/npc_t1_gcc and bench/results/mt/t1_gcc.build.meta.  The model source
# is compiler-independent and must stay sha da14bec0... (P7: lazy-pre +
# commit-changed on the g192 maskor model).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
LOCK=/home/abc/gsim-probe/build.lock
CPUS=${BUILD_CPUS:-3,4,5}
CXX=${CXX:-clang++}
MODEL=${T1_MODEL_DIR:-$ROOT/out/mt/model_t1}
RES=$ROOT/bench/results/mt
EIR=${T1_EIR:-$ROOT/out/eir/npc.eir.json}
GROUPS_FILE=${T1_GROUPS:-$ROOT/out/eir/npc.groups.g192.json}
EXPECT_MODEL_CPP=${T1_EXPECT_MODEL_CPP:-da14bec0626b4ed05affd2c5a65f5eda5bdbe364a67603aad1ab4d2400b32398}

case "$(basename "$CXX")" in
  clang*) TAG=clang ;;
  g++|gcc*|cc) TAG=gcc ;;
  *) TAG=$(basename "$CXX") ;;
esac
if [ "$TAG" = clang ]; then
  BIN=${T1_BINARY:-$ROOT/out/mt/npc_t1}
  META=$RES/t1.build.meta
else
  BIN=${T1_BINARY:-$ROOT/out/mt/npc_t1_$TAG}
  META=$RES/t1_$TAG.build.meta
fi

mkdir -p "$MODEL" "$(dirname "$BIN")" "$RES"

if [ "${T1_SKIP_CODEGEN:-0}" != "1" ]; then
  flock "$LOCK" taskset -c "$CPUS" python3 -m gen.eir.codegen \
    --eir "$EIR" --groups "$GROUPS_FILE" --cap 192 \
    --activation maskor --dirty-regs --lazy-pre --commit-changed \
    --out "$MODEL" > "$MODEL.stats.log"
else
  test -f "$MODEL/model.cpp" && test -f "$MODEL/model.h"
fi

MODEL_CPP_SHA=$(sha256sum "$MODEL/model.cpp" | cut -d' ' -f1)
if [ "$MODEL_CPP_SHA" != "$EXPECT_MODEL_CPP" ]; then
  echo "model.cpp sha $MODEL_CPP_SHA != expected $EXPECT_MODEL_CPP" >&2
  exit 5
fi

flock "$LOCK" taskset -c "$CPUS" "$CXX" -O3 -std=c++17 -I "$MODEL" \
  "$MODEL/model.cpp" "$ROOT/bench/npc_main.cpp" -o "$BIN"

{
  echo "cxx=$CXX"
  echo "cxx_version=$("$CXX" --version | head -1)"
  echo "model=$MODEL"
  echo "model_cpp_sha256=$MODEL_CPP_SHA"
  echo "model_h_sha256=$(sha256sum "$MODEL/model.h" | cut -d' ' -f1)"
  echo "stats_sha256=$(sha256sum "$MODEL/stats.json" | cut -d' ' -f1)"
  echo "binary=$BIN"
  echo "binary_sha256=$(sha256sum "$BIN" | cut -d' ' -f1)"
  echo "text_bytes=$(size -A "$BIN" | awk '$1==".text" {print $2}')"
  echo "groups=$(python3 -c "import json;print(json.load(open('$MODEL/stats.json'))['groups'])")"
  echo "eir=$EIR"
  echo "eir_sha256=$(sha256sum "$EIR" | cut -d' ' -f1)"
  echo "groups_file=$GROUPS_FILE"
  echo "groups_sha256=$(sha256sum "$GROUPS_FILE" | cut -d' ' -f1)"
  echo "flags=-O3 -std=c++17"
  echo "generator=--cap 192 --activation maskor --dirty-regs --lazy-pre --commit-changed"
} > "$META"

cat "$META"
