#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 run_demo.py --scenario data/scenarios/morning_peak.json "$@"
