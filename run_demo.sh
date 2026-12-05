#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

python3 -m ice_core_adjudicator.sample_generator --data-dir "$ROOT/data" --seed 20261206
python3 "$ROOT/rebuild_ice_index.py" rebuild \
  --data-dir "$ROOT/data" \
  --output-dir "$ROOT/output" \
  --db "$ROOT/output/ice_core_index.sqlite3" \
  --capacity 4 \
  --initial-depth 2 \
  --seed 20261206
python3 -m unittest discover -s "$ROOT/tests" -v

echo "Demo complete. Reports: $ROOT/output"
