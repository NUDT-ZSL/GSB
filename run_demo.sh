#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

SEED="${SEED:-20261207}"
SCENARIO_DIR="scenarios/seed-${SEED}"
OUTPUT_DIR="outputs/seed-${SEED}"

python3 generate_scenario.py --seed "$SEED" --output "$SCENARIO_DIR"
python3 adjudicate.py --scenario "$SCENARIO_DIR" --output "$OUTPUT_DIR"
python3 replay_simulator.py \
  --scenario "$SCENARIO_DIR" \
  --trace "$OUTPUT_DIR/adjudication_trace.json" \
  --output "$OUTPUT_DIR/replay_comparison.json" \
  --replay-trace "$OUTPUT_DIR/replay_trace_standalone.json"
python3 -m unittest discover -s tests -v
python3 -m haptic_map.cli acceptance

echo "Demo complete: $OUTPUT_DIR/capacity_report.md"

