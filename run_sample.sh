#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

python3 -m multicam_calib generate \
  --output data/synthetic \
  --seed 20261130 \
  --noise-px 0.05

python3 -m multicam_calib calibrate \
  --input data/synthetic \
  --board data/synthetic/board.json \
  --thresholds configs/default_thresholds.json \
  --max-iter 50 \
  --convergence 1e-8 \
  --report reports/calibration_report.json

python3 -m multicam_calib verify \
  --report reports/calibration_report.json \
  --input data/synthetic \
  --board data/synthetic/board.json

