#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

python3 -m py_compile main.py oral_generation_audit/*.py scripts/run_acceptance.py
python3 -m unittest discover -s tests -v
python3 scripts/run_acceptance.py --tiers smoke --generate --workers 4

echo "RUN_ALL_OK"
