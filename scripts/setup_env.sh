#!/usr/bin/env bash
# Prepare the local CPU Python environment for the adjudication component.
# The benchmark image already provides torch/numpy in the active python; this
# script verifies them and installs missing dependencies from the local index.
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"

echo "[setup] python: $($PYTHON --version 2>&1)"

if ! "$PYTHON" -c "import torch, numpy" 2>/dev/null; then
  echo "[setup] installing torch (CPU) and numpy ..."
  "$PYTHON" -m pip install --upgrade pip
  "$PYTHON" -m pip install numpy
  # CPU-only wheel keeps the install small and avoids CUDA dependencies.
  "$PYTHON" -m pip install torch --index-url https://download.pytorch.org/whl/cpu
fi

"$PYTHON" - <<'PY'
import numpy, torch
print(f"[setup] numpy={numpy.__version__} torch={torch.__version__} "
      f"cuda_available={torch.cuda.is_available()}")
a = torch.randn(4, 8, dtype=torch.float16)
b = torch.randn(8, 4, dtype=torch.float16)
assert torch.isfinite((a @ b).float()).all()
print("[setup] float16 CPU probe OK")
PY

if "$PYTHON" -c "import pytest" 2>/dev/null; then
  echo "[setup] pytest available"
else
  echo "[setup] installing pytest (dev) ..."
  "$PYTHON" -m pip install pytest
fi

echo "[setup] done. Run: bash run.sh  (or)  python3 run_acceptance.py"
