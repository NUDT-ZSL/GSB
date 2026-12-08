#!/usr/bin/env bash
# One-command acceptance: regenerate fixed-seed data/truth, run all scenarios,
# adjudicate R1..R8 and write reports/acceptance_summary.json + acceptance_report.md.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONHASHSEED=0
export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
exec python3 run_acceptance.py "$@"
