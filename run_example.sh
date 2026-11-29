#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
python3 -c 'import numpy; print("NumPy", numpy.__version__)'
python3 -m exhibit_pipeline demo --out artifacts/demo "$@"

