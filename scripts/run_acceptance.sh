#!/usr/bin/env bash
# One-command acceptance: install deps, run tests and the end-to-end verification.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pip install --quiet -r requirements.txt
python3 -m pytest tests/ -q
python3 run_acceptance.py "${1:-output/contract_review}"
