#!/usr/bin/env bash
set -euo pipefail

python3 scenario_runner.py \
  --seed 20260301 \
  --count 8 \
  --scenario all \
  --out-dir artifacts/scenarios
