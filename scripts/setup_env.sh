#!/usr/bin/env bash
# Prepare the Python 3 runtime and ensure NumPy is available.
# The task only requires NumPy; the diagnostic SVG is generated with the
# standard library, and the PNG companion uses Matplotlib when present.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "== Python =="
python3 --version

if python3 -c "import numpy" 2>/dev/null; then
  python3 -c "import numpy; print('NumPy already available:', numpy.__version__)"
else
  echo "NumPy missing; installing from requirements.txt ..."
  python3 -m pip install -r requirements.txt
fi

python3 -c "import numpy; print('NumPy', numpy.__version__, 'ready')"
echo "Environment OK."
