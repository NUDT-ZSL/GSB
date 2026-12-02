#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
bash scripts/generate_samples.sh
PYTHONPATH=. python3 -m unittest discover -s tests
python3 scripts/verify_acceptance.py
