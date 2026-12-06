#!/usr/bin/env bash
# Run the NPC prototype model on one image and check the result.
set -euo pipefail

usage() {
  cat <<EOF
usage: $0 BIN IMAGE [CYCLES] [options]
  --uart-out FILE    write UART bytes (prototype harness)
  --golden FILE      require UART sha256 to match FILE
  --cycles N         require the reported cycle count to be N
  --trap good        require HIT GOOD TRAP (default: good)
  --timeout S        wall timeout (default: 900)
  --pin LIST         set GSIM_MT_PIN (comma-separated CPUs for MT workers);
                     the caller still supplies the core set, e.g.
                     taskset -c 3,4 ./release/run.sh out/release/npc_t2 ...
EOF
}

[ $# -ge 2 ] || { usage >&2; exit 2; }
BIN=$1
IMAGE=$2
shift 2
CYCLES=
UART=
GOLDEN=
EXPECT_CYCLES=
EXPECT_TRAP=good
TIMEOUT=900
PIN=${GSIM_MT_PIN:-}
while [ $# -gt 0 ]; do
  case "$1" in
    --uart-out) UART=$2; shift 2 ;;
    --golden) GOLDEN=$2; shift 2 ;;
    --cycles) EXPECT_CYCLES=$2; shift 2 ;;
    --trap) EXPECT_TRAP=$2; shift 2 ;;
    --timeout) TIMEOUT=$2; shift 2 ;;
    --pin) PIN=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) CYCLES=$1; shift ;;
  esac
done

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
# MT builds read the worker pin list from the environment; T=1 ignores it.
if [ -n "$PIN" ]; then export GSIM_MT_PIN="$PIN"; fi
CMD=(timeout "$TIMEOUT" "$BIN" "$IMAGE")
if [ -n "$CYCLES" ]; then CMD+=("$CYCLES"); fi
if [ -n "$UART" ]; then CMD+=(--uart-out "$UART"); fi

set +e
"${CMD[@]}" >"$TMP/stdout" 2>"$TMP/stderr"
RC=$?
set -e
cat "$TMP/stdout"
cat "$TMP/stderr" >&2

if [ "$EXPECT_TRAP" = good ] && ! grep -q "HIT GOOD TRAP" "$TMP/stderr"; then
  echo "FAIL: no HIT GOOD TRAP (rc=$RC)" >&2
  exit 1
fi
if [ -n "$EXPECT_CYCLES" ]; then
  OBS=$(sed -n 's/.*cycles = \([0-9][0-9]*\).*/\1/p' "$TMP/stderr" | head -1)
  if [ "$OBS" != "$EXPECT_CYCLES" ]; then
    echo "FAIL: cycles $OBS != $EXPECT_CYCLES" >&2
    exit 1
  fi
fi
if [ -n "$GOLDEN" ]; then
  if [ ! -f "$UART" ]; then
    echo "FAIL: no UART file at $UART" >&2
    exit 1
  fi
  A=$(sha256sum "$GOLDEN" | cut -d' ' -f1)
  B=$(sha256sum "$UART" | cut -d' ' -f1)
  if [ "$A" != "$B" ]; then
    echo "FAIL: UART sha256 $B != $A" >&2
    exit 1
  fi
  echo "PASS: UART sha256 $B"
fi
echo "PASS: rc=$RC"
