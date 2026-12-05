#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON:-python3}"
echo "Using Python: $($PYTHON_BIN --version)"

if ! "$PYTHON_BIN" -c "import tkinter" >/dev/null 2>&1; then
  echo "Tkinter is missing. On Debian/Ubuntu install it with:"
  echo "  sudo apt-get update && sudo apt-get install -y python3-tk"
  exit 1
fi

if [[ ! -d ".venv" ]]; then
  "$PYTHON_BIN" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python - <<'PY'
import numpy
import PIL
import tkinter
print(f"numpy={numpy.__version__}")
print(f"Pillow={PIL.__version__}")
print(f"Tk={tkinter.TkVersion}")
PY

echo "Environment ready. Activate with: source .venv/bin/activate"
echo "Run: python main.py analyze && python main.py gui"
