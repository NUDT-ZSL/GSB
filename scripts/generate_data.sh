#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON:-python3}"
OUT="${OUT:-data}"

"$PYTHON_BIN" -m haptic_train.generate --out "$OUT"
for scale in edge base triple; do
  "$PYTHON_BIN" -m haptic_train.reference "$OUT/$scale"
done
