#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SCALE="${SCALE:-smoke}"
DATA="${DATA:-data/${SCALE}}"
OUT="${OUT:-output/acceptance-${SCALE}}"
PYTHON="${PYTHON:-python3}"
PROFILES="${PROFILES:-standard compact}"

echo "[1/3] generate ${SCALE} dataset -> ${DATA}"
"${PYTHON}" main.py generate --scale "${SCALE}" --out "${DATA}"

for profile in ${PROFILES}; do
  echo "[2/3] run ${profile} -> ${OUT}/${profile}"
  "${PYTHON}" main.py run \
    --input "${DATA}" \
    --output "${OUT}/${profile}" \
    --profile "${profile}"
done

echo "[3/3] aggregate acceptance reports"
"${PYTHON}" scripts/aggregate_acceptance.py --root "${OUT}" --scale "${SCALE}"
