#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

mkdir -p artifacts

python3 -m compileall -q sorting_kernel main.py scripts tests
python3 -m unittest discover -s tests
python3 scripts/acceptance_check.py > artifacts/acceptance_report.json

echo "All checks passed. Acceptance report: artifacts/acceptance_report.json"
