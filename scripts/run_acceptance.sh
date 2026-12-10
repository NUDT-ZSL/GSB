#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
python3 -m component_quality acceptance \
  --workdir artifacts/acceptance_work \
  --out artifacts/result.json \
  --trace artifacts/trace.jsonl

python3 -m pytest -q tests/test_component_quality.py
