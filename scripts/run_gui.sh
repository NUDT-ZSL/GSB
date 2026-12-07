#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

if ! python3 - <<'PY'
import tkinter
PY
then
  echo "System tkinter is missing; the application will use vendor/tk-runtime fallback." >&2
  echo "For a system installation, run: sudo apt-get update && sudo apt-get install -y python3-tk" >&2
fi

exec python3 main.py gui "$@"
