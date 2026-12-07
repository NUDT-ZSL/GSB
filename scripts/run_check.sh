#!/usr/bin/env bash
# One-shot acceptance: run the verifier on the constructed samples, then pytest.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY="${PYTHON:-python3}"
fi

echo "[check] interpreter: $($PY -c 'import sys; print(sys.executable)')"
"$PY" -c "import numpy, sqlite3; print('[check] numpy', numpy.__version__, '| sqlite', sqlite3.sqlite_version)"

echo "[check] 1/2 running legal_verify on samples/ -> output/"
"$PY" -m legal_verify verify samples output

echo "[check] 2/2 running pytest"
"$PY" -m pytest -q

echo "[check] ALL GREEN: embedded truth passed and tests passed."
