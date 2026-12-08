#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
"$ROOT/scripts/build.sh"

SEED="${SEED:-20261209}"
OUT="${OUT:-$ROOT/work/example}"
exec "$ROOT/build/gsb_example" --out "$OUT" --seed "$SEED"
