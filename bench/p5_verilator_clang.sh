#!/usr/bin/env bash
# Rebuild the Verilator-generated NPC C++ model with clang++ -O3 and relink it
# against the existing GCC-compiled harness objects.  Fair-baseline helper.
set -euo pipefail

SRC=${SRC:?Verilator obj_dir}
OUT=${OUT:?output directory}
CXX=${CXX:-clang++}
VR=${VERILATOR_ROOT:-/usr/share/verilator}
JOBS=${JOBS:-2}

mkdir -p "$OUT/obj"
rm -f "$OUT"/obj/*.o

cp "$SRC"/Vriscv32e_npc_SimTop*.cpp "$SRC"/Vriscv32e_npc_SimTop*.h "$OUT/obj/"
rm -f "$OUT"/obj/*.gch

CPPFLAGS=(
  -I"$OUT/obj" -I"$VR/include" -I"$VR/include/vltstd"
  -DVERILATOR=1 -DVM_COVERAGE=0 -DVM_SC=0 -DVM_TIMING=0
  -DVM_TRACE=0 -DVM_TRACE_FST=0 -DVM_TRACE_VCD=0 -DVM_TRACE_SAIF=0
  -DVM_VPI=0 -DVM_PREFIX_INCLUDE='<Vriscv32e_npc_SimTop.h>'
  -faligned-new -fcf-protection=none -Wno-unused-parameter
  -Wno-unused-variable -Wno-unused-but-set-variable
)
CFLAGS=(-O3 -std=c++20 -DVRISCV32E_NPC)

cd "$OUT/obj"
printf '%s\n' Vriscv32e_npc_SimTop*.cpp "$VR/include/verilated.cpp" \
  "$VR/include/verilated_threads.cpp" | \
  xargs -P "$JOBS" -I{} bash -c \
  'src="$1"; base=$(basename "$src" .cpp); '"$CXX"' "${@:2}" -c "$src" -o "$base.o"' \
  _ {} "${CFLAGS[@]}" "${CPPFLAGS[@]}"

mapfile -t USER_OBJS < <(find "$SRC" -maxdepth 1 -name '*.o' \
  ! -name 'Vriscv32e_npc_SimTop*' ! -name 'verilated*.o' ! -name 'std_module.o' \
  | sort)

"$CXX" -O3 -o "$OUT/ysyx_npc_clang" "$OUT"/obj/*.o "${USER_OBJS[@]}" \
  -lcapstone -lreadline -ldl -pthread -lpthread -latomic
echo "built $OUT/ysyx_npc_clang"
