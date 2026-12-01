#!/usr/bin/env bash
set -euo pipefail
python3 --version
python3 - <<'PY'
import sys
print("Python executable:", sys.executable)
print("Standard library only: OK")
PY
