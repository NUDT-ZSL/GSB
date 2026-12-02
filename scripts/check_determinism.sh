#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

python3 main.py generate --seed 20261203 --shard-count 8 --batch-count 14 --out-dir "$TMP_DIR/a" >/dev/null
python3 main.py generate --seed 20261203 --shard-count 8 --batch-count 14 --out-dir "$TMP_DIR/b" >/dev/null
cmp "$TMP_DIR/a/case.json" "$TMP_DIR/b/case.json"
cmp "$TMP_DIR/a/manifest.json" "$TMP_DIR/b/manifest.json"
cmp "$TMP_DIR/a/requests.json" "$TMP_DIR/b/requests.json"

python3 main.py run --case "$TMP_DIR/a/case.json" --output "$TMP_DIR/r1.json" >/dev/null
python3 main.py run --case "$TMP_DIR/a/case.json" --output "$TMP_DIR/r2.json" >/dev/null
cmp "$TMP_DIR/r1.json" "$TMP_DIR/r2.json"
sha256sum "$TMP_DIR/r1.json"
echo "Determinism check passed: generated inputs and run JSON are byte-identical."
