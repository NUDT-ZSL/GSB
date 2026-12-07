#!/usr/bin/env bash
# One-command acceptance: regenerate fixed-seed samples, run the full pipeline,
# independent reference verification, determinism check and unit tests.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY=python3
fi

"$PY" run_pipeline.py all
"$PY" -m unittest discover -s tests -v
