#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

python3 --version
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
python3 - <<'PY'
import sys
import numpy as np
print(f"Python {sys.version.split()[0]}")
print(f"NumPy {np.__version__}")
PY

echo "Environment ready. Run: bash run_demo.sh"
