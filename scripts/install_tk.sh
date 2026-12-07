#!/usr/bin/env bash
set -euo pipefail

# Install the system Tk runtime required by the tkinter diagnostic view.
# On Ubuntu/WSL Ubuntu this provides /usr/bin/python3-tk and libtk8.6.
if python3 - <<'PY'
import tkinter
PY
then
  echo "tkinter already available: $(python3 -c 'import tkinter; print(tkinter.TkVersion)')"
  exit 0
fi

if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y python3-tk
else
  echo "Unsupported package manager. Install python3-tk using the system package manager." >&2
  exit 1
fi

python3 - <<'PY'
import tkinter
print("tkinter OK", tkinter.TkVersion)
PY
