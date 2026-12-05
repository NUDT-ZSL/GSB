#!/usr/bin/env bash
set -euo pipefail
if python3 -c 'import numpy' >/dev/null 2>&1; then
  python3 -c 'import numpy; print("NumPy", numpy.__version__, "already available")'
else
  python3 -m pip install --user -r requirements.txt
fi

