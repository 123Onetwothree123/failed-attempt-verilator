#!/bin/bash
set -u
G1=/home/abc/gsim-sv-proto-g1
G2=/home/abc/gsim-sv-proto-g2
G1_BASE=14a0f96
G2_BASE=e34b165
deadline=$((SECONDS + ${1:-1800}))
while [ $SECONDS -lt $deadline ]; do
  g1_head=$(git -C "$G1" rev-parse --short HEAD)
  g2_head=$(git -C "$G2" rev-parse --short HEAD)
  if [ "$g1_head" != "$G1_BASE" ] || [ "$g2_head" != "$G2_BASE" ]; then
    echo "worker change: g1=$g1_head g2=$g2_head"
    ls -l "$G1/out/npc.ir.json" 2>/dev/null || true
    exit 0
  fi
  sleep 30
done
echo "watch timeout: g1=$g1_head g2=$g2_head"
