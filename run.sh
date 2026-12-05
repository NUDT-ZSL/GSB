#!/usr/bin/env bash
# GemTrace evaluation entry point: generate fixed-seed sample -> trace ->
# gap analysis -> local update -> replay -> diagnostics -> acceptance verify.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
if ! "$PY" -c "import numpy" 2>/dev/null; then
  for candidate in /home/liang/.feedback/python-base/bin/python3 /usr/bin/python3 python3; do
    if "$candidate" -c "import numpy" 2>/dev/null; then PY="$candidate"; break; fi
  done
fi
export PYTHONHASHSEED=0
export PYTHONDONTWRITEBYTECODE=1
"$PY" -c "import numpy" 2>/dev/null || { echo "NumPy missing; run ./setup_env.sh"; exit 2; }
exec "$PY" -m gemtrace.cli all --data data --out out "$@"
