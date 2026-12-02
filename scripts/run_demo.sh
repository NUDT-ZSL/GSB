#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SEED="${SEED:-20261203}"
DRAWS="${DRAWS:-1200}"
OUT="${OUT:-output/demo}"

python3 -m pip install -r requirements.txt

python3 draw_simulator.py run \
  --seed "$SEED" \
  --events events.json \
  --threshold 8 \
  --draws "$DRAWS" \
  --output-dir "$OUT/baseline" \
  --guarantee-config guarantee_config.json \
  --tolerance 0.20 \
  --timeline-width 24 \
  --timeline-start 1 \
  --timeline-end 96 \
  --compare-events events_weight_adjusted.json \
  --compare-threshold 8 \
  --compare-output-dir "$OUT/weight_adjusted"

python3 draw_simulator.py run \
  --seed "$SEED" \
  --events events.json \
  --threshold 8 \
  --draws "$DRAWS" \
  --output-dir "$OUT/threshold_comparison/n8" \
  --guarantee-config guarantee_config.json \
  --tolerance 0.20 \
  --compare-threshold 6 \
  --compare-output-dir "$OUT/threshold_comparison/n6"

python3 scripts/verify_outputs.py "$OUT/baseline"
python3 scripts/verify_outputs.py "$OUT/weight_adjusted"
python3 scripts/verify_outputs.py "$OUT/threshold_comparison/n8"
python3 scripts/verify_outputs.py "$OUT/threshold_comparison/n6"

python3 -m unittest discover -s tests -v

echo "Demo outputs are under $OUT"
