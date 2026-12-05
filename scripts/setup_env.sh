#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m pip install -r requirements.txt
python3 - <<'PY'
import numpy
import PIL
print(f"numpy {numpy.__version__}")
print(f"Pillow {PIL.__version__}")
PY
