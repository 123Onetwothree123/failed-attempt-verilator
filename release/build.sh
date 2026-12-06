#!/usr/bin/env bash
# Reproducible release build for the GSIM-style NPC model.
#
# Default model: P14 casefold EIR/groups (g128, maskor, lazy-pre,
# commit-changed).  Default compiler: clang++ -O3 -flto (portable).
# Fastest measured: --pgo --march=x86-64-v3 (2.659 s primary microbench,
# 1.064x vs GSIM in the P14b g128 gate); BOLT 2.768 s (1.022x).
# See RELEASE.md and P14B-REPORT.md.
# Portable PGO backup: clang PGO (no -LTO, generic ISA), or GCC PGO.
#
# Multi-threading is opt-in with --threads N (N > 1).  T=1 keeps the exact
# release layout: $OUT/model and $OUT/npc.  An MT build uses $OUT/model_t$N
# and $OUT/npc_t$N, codegen --threads N, and links with -pthread -latomic.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${OUT:-$ROOT/out/release}
EIR=${EIR:-$ROOT/out/eir/npc.eir.json}
GROUP_FILE=${GROUP_FILE:-$ROOT/out/eir/npc.groups.g128.json}
MODEL_ENV=${MODEL:-}
MODEL=
MODEL_EXPLICIT=0
MAIN=${MAIN:-$ROOT/bench/npc_main.cpp}
TRAIN_IMAGE=${TRAIN_IMAGE:-/home/abc/ysyx-workbench/am-kernels/benchmarks/microbench/build/microbench-riscv64gc-npc.bin}
TRAIN_CYCLES=${TRAIN_CYCLES:-200000}
BUILD_LOCK=${BUILD_LOCK:-}
KIND=clang
CXX=clang++
FLAGS="-O3 -std=c++17"
PGO=0
LTO=auto
MARCH=
BOLT=0
BOLT_DATA=${BOLT_DATA:-}
BOLT_RUNS=${BOLT_RUNS:-15}
BOLT_FREQ=${BOLT_FREQ:-50000}
BOLT_CPU=${BOLT_CPU:-${TRAIN_CPU:-2}}
REGEN=0
THREADS=1
PARTITION=auto
PARTITION_SET=0
PIN=${GSIM_MT_PIN:-}
AUTOTUNE=0
AUTOTUNE_BUDGET=${AUTOTUNE_BUDGET:-600}

usage() {
  cat <<EOF
usage: $0 [--pgo] [--gcc|--clang] [--lto|--no-lto] [--march ISA]
          [--bolt] [--threads N] [--partition FILE] [--pin LIST]
          [--regenerate] [--out DIR] [--model DIR] [--autotune] [--budget S]
  --pgo          profile-guided build; compiler selected by --gcc/--clang
                 clang PGO uses -fprofile-instr-generate/use + llvm-profdata
                 GCC PGO uses -fprofile-generate/use (no-v3 backup)
  --bolt         opt-in post-link BOLT layout (T=1 only).  Uses BOLT_DATA
                 if set, otherwise records TRAIN_IMAGE for BOLT_RUNS runs at
                 BOLT_FREQ samples/s (needs perf/perf2bolt; run as root or
                 with passwordless sudo).  BOLT did not stack with PGO.
  --gcc          GCC compiler (plain by default)
  --clang        clang compiler (plain by default)
  --lto          force link-time optimization on
  --no-lto       disable link-time optimization
                 default: clang plain T=1 uses -flto; PGO and MT do not
  --march ISA    append -march=ISA, e.g. x86-64-v3 (host-specific)
  --autotune     codegen parameter autotune (P10); see AUTOTUNE.md
  --budget S     autotune wall-clock budget in seconds (default 600)
  --threads N    opt-in MT build, 1..8 (default: 1)
                 N=1: $OUT/model + $OUT/npc, byte-identical T=1 model
                 N>1: $OUT/model_tN + $OUT/npc_tN, codegen --threads N
  --partition F  owner map for N>1 (default: auto)
                 NPC T=2 defaults to bench/mt/owner_map_t2_skew.json when
                 present; this is the least-bad point, not a speedup point.
                 NPC T=4/T=8 default to auto; T=4 is unverified and may be
                 slower.  Generic designs should use auto.
  --pin LIST     comma-separated CPUs for GSIM_MT_PIN (not enforced here);
                 also used as the PGO training CPU set for N>1
  --regenerate   rerun gen.eir.codegen even if MODEL/model.cpp exists
  --out DIR      output root (default: $OUT)
  --model DIR    model source directory (default: $OUT/model, or model_tN for MT)
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --pgo) PGO=1; shift ;;
    --gcc) CXX=g++; shift ;;
    --clang) CXX=clang++; shift ;;
    --lto) LTO=1; shift ;;
    --no-lto) LTO=0; shift ;;
    --march) MARCH=$2; shift 2 ;;
    --march=*) MARCH=${1#--march=}; shift ;;
    --bolt) BOLT=1; shift ;;
    --autotune) AUTOTUNE=1; shift ;;
    --budget) AUTOTUNE_BUDGET=$2; shift 2 ;;
    --threads) THREADS=$2; shift 2 ;;
    --partition) PARTITION=$2; PARTITION_SET=1; shift 2 ;;
    --pin) PIN=$2; shift 2 ;;
    --regenerate) REGEN=1; shift ;;
    --out) OUT=$2; shift 2 ;;
    --model) MODEL=$2; MODEL_EXPLICIT=1; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

if [ "$AUTOTUNE" = 1 ] && [ "$THREADS" -gt 1 ]; then
  echo "--autotune is single-thread only (--threads 1)" >&2
  exit 2
fi
# BOLT reorders the same hot settle blocks as the tuned chunk size; the two
# measured as non-additive (AUTOTUNE.md), so make the choice explicit.
if [ "$AUTOTUNE" = 1 ] && [ "$BOLT" = 1 ]; then
  echo "--autotune and --bolt are not additive; pick one" >&2
  exit 2
fi

case "$THREADS" in
  ''|*[!0-9]*) echo "--threads must be an integer 1..8" >&2; exit 2 ;;
esac
if [ "$THREADS" -lt 1 ] || [ "$THREADS" -gt 8 ]; then
  echo "--threads must be 1..8 (got $THREADS)" >&2
  exit 2
fi
MT=0
if [ "$THREADS" -gt 1 ]; then MT=1; fi
if [ "$BOLT" = 1 ] && [ "$MT" = 1 ]; then
  echo "--bolt supports T=1 only" >&2
  exit 2
fi

case "$(basename "$CXX")" in
  g++|gcc|*-g++|*-gcc) COMPILER=gcc ;;
  *) COMPILER=clang ;;
esac
if [ "$PGO" = 1 ]; then
  if [ "$COMPILER" = gcc ]; then KIND=gcc-pgo; else KIND=clang-pgo; fi
else
  KIND=$COMPILER
fi
if [ "$LTO" = auto ]; then
  if [ "$KIND" = clang ] && [ "$MT" = 0 ]; then LTO=1; else LTO=0; fi
fi
if [ "$LTO" = 1 ]; then FLAGS="$FLAGS -flto"; fi
if [ -n "$MARCH" ]; then FLAGS="$FLAGS -march=$MARCH"; fi
# BOLT needs static relocations to rewrite and reorder functions; --emit-relocs
# does not change the generated code (verified: .text byte-identical).
if [ "$BOLT" = 1 ]; then FLAGS="$FLAGS -Wl,--emit-relocs"; fi
LLVM_PROFDATA=${LLVM_PROFDATA:-llvm-profdata}

# Model and binary layout: T=1 is unchanged; each MT thread count has its own
# directory and binary so a previous T=1 build is never overwritten.
if [ "$MODEL_EXPLICIT" = 1 ]; then
  : # --model already set MODEL
elif [ -n "$MODEL_ENV" ]; then
  MODEL=$MODEL_ENV
else
  if [ "$MT" = 1 ]; then MODEL=$OUT/model_t$THREADS; else MODEL=$OUT/model; fi
fi
if [ "$MT" = 1 ]; then BIN=$OUT/npc_t$THREADS; else BIN=$OUT/npc; fi

# NPC T=2 has one measured least-bad owner map.  It is a damage-limitation
# default, not a claim that MT is faster than T=1.  Larger T has no map that
# passed the design screen, so fall back to auto and say so.
MT_PART_NOTE=
if [ "$MT" = 1 ]; then
  if [ "$PARTITION_SET" = 0 ]; then
    if [ "$THREADS" = 2 ] && [ -f "$ROOT/bench/mt/owner_map_t2_skew.json" ]; then
      PARTITION=$ROOT/bench/mt/owner_map_t2_skew.json
      MT_PART_NOTE="NPC T=2 default is the least-bad skew map, not a speedup point"
    else
      PARTITION=auto
      if [ "$THREADS" -gt 2 ]; then
        MT_PART_NOTE="NPC T=$THREADS has no validated owner map; using auto (may be slower)"
      fi
    fi
  fi
  case "$PARTITION" in
    auto|active_bal|blockcyclic) ;;
    *)
      if [ ! -f "$PARTITION" ]; then
        echo "warning: partition file '$PARTITION' not found; using auto" >&2
        PARTITION=auto
      else
        # Codegen runs from $ROOT; pin a user-relative path to absolute.
        PARTITION=$(cd "$(dirname "$PARTITION")" && pwd)/$(basename "$PARTITION")
      fi
      ;;
  esac
fi

# PGO training CPU set.  T=1 keeps TRAIN_CPU (default core 2); MT uses
# TRAIN_CPUS or the per-T dedicated set, or --pin when it names enough CPUs.
count_cpus() { awk -F, '{print NF}' <<<"$1"; }
default_cpus() {
  case "$1" in
    1) echo "${TRAIN_CPU:-2}" ;;
    2) echo "3,4" ;;
    3) echo "3,4,5" ;;
    4) echo "3,4,5,8" ;;
    5) echo "3,4,5,6,8" ;;
    6) echo "3,4,5,6,7,8" ;;
    7) echo "3,4,5,6,7,8,9" ;;
    8) echo "3,4,5,8,9,10,11,12" ;;
  esac
}
TRAIN_CPUS=
if [ "$MT" = 1 ]; then
  TRAIN_CPUS=${TRAIN_CPUS:-$(default_cpus "$THREADS")}
  if [ -n "$PIN" ] && [ "$(count_cpus "$PIN")" -ge "$THREADS" ]; then
    TRAIN_CPUS=$PIN
  elif [ -n "$PIN" ]; then
    echo "warning: --pin names fewer than $THREADS CPUs; workers wrap around the list" >&2
  fi
fi

mkdir -p "$OUT"

# P10 autotune is an opt-in early exit: it selects a codegen parameter set
# and builds the model itself.  Without --autotune the rest of this script is
# the unchanged P7/P14 release path.
if [ "$AUTOTUNE" = 1 ]; then
  ATIR=${AUTOTUNE_IR:-$ROOT/out/stage1/npc-n1.ir.json}
  if [ ! -f "$ATIR" ]; then
    echo "--autotune needs the v1 IR (AUTOTUNE_IR, default $ATIR)" >&2
    exit 2
  fi
  ATOUT=${AUTOTUNE_OUT:-$OUT/autotune}
  ATARGS=(run --ir "$ATIR" --budget "$AUTOTUNE_BUDGET" --out "$ATOUT")
  ATARGS+=(--image-kind "${AUTOTUNE_KIND:-primary}")
  if [ -n "${AUTOTUNE_IMAGE:-}" ]; then
    ATARGS+=(--image "$AUTOTUNE_IMAGE")
  fi
  if [ -n "${AUTOTUNE_CYCLES:-}" ]; then
    ATARGS+=(--cycles "$AUTOTUNE_CYCLES")
  fi
  if [ -n "${AUTOTUNE_GOLDEN:-}" ]; then
    ATARGS+=(--golden "$AUTOTUNE_GOLDEN")
  fi
  if python3 "$ROOT/bench/p10_autotune.py" "${ATARGS[@]}"; then
    # The 3-5 round screen is noisy on a shared host; confirm a selected
    # candidate over more rounds before copying it into the release layout.
    python3 "$ROOT/bench/p10_autotune.py" confirm --out "$ATOUT" \
      --rounds 15 --cpu "${AUTOTUNE_CPU:-17}" || true
    SELBIN=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["selected_binary"])' "$ATOUT/autotune.json")
    SELMODEL=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["selected_model"])' "$ATOUT/autotune.json")
    cp "$SELBIN" "$OUT/npc"
    rm -rf "$OUT/model"
    mkdir -p "$OUT/model"
    cp -a "$SELMODEL"/. "$OUT/model"/
    echo "built $OUT/npc (autotune, budget ${AUTOTUNE_BUDGET}s)"
    exit 0
  fi
  echo "autotune did not complete; falling back to default g128" >&2
fi

locked() {
  if [ -n "$BUILD_LOCK" ]; then
    flock "$BUILD_LOCK" "$@"
  else
    "$@"
  fi
}

# For MT, reuse a model only if it was generated with the same threads and
# owner map.  The T=1 path keeps the original "reuse if model.cpp exists".
STAMP=$MODEL/.mt-stamp
WANT_STAMP="threads=$THREADS partition=$PARTITION absorb=poll"
REGEN_NOW=0
if [ "$REGEN" = 1 ] || [ ! -f "$MODEL/model.cpp" ]; then
  REGEN_NOW=1
elif [ "$MT" = 1 ] && [ "$(cat "$STAMP" 2>/dev/null || true)" != "$WANT_STAMP" ]; then
  REGEN_NOW=1
fi
if [ "$REGEN_NOW" = 1 ]; then
  mkdir -p "$MODEL"
  CODEGEN=(python3 -m gen.eir.codegen --eir "$EIR" --groups "$GROUP_FILE" \
    --cap 128 --out "$MODEL" --dirty-regs --activation=maskor --lazy-pre \
    --commit-changed)
  if [ "$MT" = 1 ]; then
    CODEGEN+=(--threads "$THREADS" --partition "$PARTITION" --mt-absorb poll)
  fi
  (cd "$ROOT" && "${CODEGEN[@]}")
  if [ "$MT" = 1 ]; then printf '%s\n' "$WANT_STAMP" >"$STAMP"; fi
fi

compile() {
  if [ "$MT" = 1 ]; then
    locked "$CXX" $FLAGS -I "$MODEL" "$MODEL/model.cpp" "$MAIN" -o "$BIN" \
      "$@" -pthread -latomic
  else
    locked "$CXX" $FLAGS -I "$MODEL" "$MODEL/model.cpp" "$MAIN" -o "$BIN" "$@"
  fi
}

bolt_postlink() {
  command -v llvm-bolt >/dev/null 2>&1 || {
    echo "--bolt: llvm-bolt not found" >&2; exit 1; }
  command -v perf2bolt >/dev/null 2>&1 || {
    echo "--bolt: perf2bolt not found" >&2; exit 1; }
  local data=$BOLT_DATA
  if [ -z "$data" ]; then
    local perf=(perf)
    if [ "$(id -u)" != 0 ]; then perf=(sudo -n perf); fi
    rm -f "$OUT/bolt.perf.data"
    "${perf[@]}" record -e cycles:u -F "$BOLT_FREQ" \
      -o "$OUT/bolt.perf.data" -- bash -c '
        bin=$1; image=$2; runs=$3; cpu=$4
        for _ in $(seq 1 "$runs"); do
          taskset -c "$cpu" "$bin" "$image" >/dev/null 2>&1 || true
        done' _ "$BIN" "$TRAIN_IMAGE" "$BOLT_RUNS" "$BOLT_CPU"
    if [ "$(id -u)" != 0 ]; then
      # perf ran through sudo and wrote a root-owned file.
      sudo -n chown "$(id -u):$(id -g)" "$OUT/bolt.perf.data" \
        2>/dev/null || true
    fi
    # --strict=0: this binary has one .eh_frame PC64 relocation that BOLT's
    # strict relocation checker leaves unclaimed; it is not in .text.
    perf2bolt "$BIN" -p "$OUT/bolt.perf.data" -o "$OUT/bolt.fdata" \
      -ba --strict=0
    data=$OUT/bolt.fdata
  fi
  echo "  bolt: data=$data runs=$BOLT_RUNS freq=$BOLT_FREQ"
  llvm-bolt "$BIN" -data "$data" \
    -reorder-blocks=ext-tsp -reorder-functions=hfsort \
    -split-functions -split-all-cold -o "$BIN.bolt"
  mv "$BIN.bolt" "$BIN"
}

case "$KIND" in
  clang|gcc)
    compile
    ;;
  gcc-pgo)
    if [ "$MT" = 1 ]; then
      PROFILE=$OUT/pgo-profile-t$THREADS
    else
      PROFILE=$OUT/pgo-profile
    fi
    rm -rf "$PROFILE"
    mkdir -p "$PROFILE"
    compile "-fprofile-generate=$PROFILE"
    # The training run is expected to stop at the cycle cap (exit 1).
    if [ "$MT" = 1 ]; then
      locked env GSIM_MT_PIN="$TRAIN_CPUS" taskset -c "$TRAIN_CPUS" \
        "$BIN" "$TRAIN_IMAGE" "$TRAIN_CYCLES" >/dev/null 2>&1 || true
    else
      locked taskset -c "${TRAIN_CPU:-2}" "$BIN" "$TRAIN_IMAGE" \
        "$TRAIN_CYCLES" >/dev/null 2>&1 || true
    fi
    if ! find "$PROFILE" -name '*.gcda' -print -quit | grep -q .; then
      echo "PGO training produced no .gcda in $PROFILE" >&2
      exit 1
    fi
    compile "-fprofile-use=$PROFILE" -fprofile-correction
    ;;
  clang-pgo)
    if [ "$MT" = 1 ]; then
      PROFILE=$OUT/pgo-profile-t$THREADS
    else
      PROFILE=$OUT/pgo-profile
    fi
    rm -rf "$PROFILE"
    mkdir -p "$PROFILE"
    compile "-fprofile-instr-generate=$PROFILE/npc.profraw"
    # The training run is expected to stop at the cycle cap (exit 1).
    if [ "$MT" = 1 ]; then
      locked env GSIM_MT_PIN="$TRAIN_CPUS" taskset -c "$TRAIN_CPUS" \
        "$BIN" "$TRAIN_IMAGE" "$TRAIN_CYCLES" >/dev/null 2>&1 || true
    else
      locked taskset -c "${TRAIN_CPU:-2}" "$BIN" "$TRAIN_IMAGE" \
        "$TRAIN_CYCLES" >/dev/null 2>&1 || true
    fi
    if [ ! -f "$PROFILE/npc.profraw" ]; then
      echo "PGO training produced no $PROFILE/npc.profraw" >&2
      exit 1
    fi
    "$LLVM_PROFDATA" merge -o "$PROFILE/npc.profdata" \
      "$PROFILE/npc.profraw"
    compile "-fprofile-instr-use=$PROFILE/npc.profdata"
    ;;
esac

if [ "$BOLT" = 1 ]; then
  if [ "$PGO" = 1 ]; then
    echo "warning: BOLT regressed PGO by ~10% in P11; see P11 report" >&2
  fi
  bolt_postlink
fi

if [ "$MT" = 1 ]; then
  echo "built $BIN ($KIND, threads=$THREADS, $("$CXX" --version | head -1))"
else
  echo "built $BIN ($KIND, $("$CXX" --version | head -1))"
fi
echo "  flags: $FLAGS"
if command -v size >/dev/null 2>&1; then
  if [ "$BOLT" = 1 ]; then
    size -A "$BIN" | awk '$1==".bolt.org.text"{old=$2}
      $1==".text"{hot=$2} $1==".text.cold"{cold=$2}
      END{printf "  .text: %d B hot + %d B cold + %d B old = %d B\n",
                  hot, cold, old, hot+cold+old}'
  else
    size -A "$BIN" | awk '$1==".text"{print "  .text: "$2" B"}'
  fi
fi
sha256sum "$BIN"
if [ "$MT" = 1 ]; then
  echo "  mt: threads=$THREADS partition=$PARTITION absorb=poll"
  if [ -n "$MT_PART_NOTE" ]; then echo "  note: $MT_PART_NOTE"; fi
  if [ -n "$PIN" ]; then
    echo "  run: GSIM_MT_PIN=$PIN ./release/run.sh $BIN IMAGE_BIN --pin $PIN ..."
  else
    echo "  run: GSIM_MT_PIN=<cpus> ./release/run.sh $BIN IMAGE_BIN --pin <cpus> ..."
  fi
  echo "  pin the collection with taskset (e.g. taskset -c $TRAIN_CPUS) as well"
fi
