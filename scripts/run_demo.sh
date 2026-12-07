#!/usr/bin/env bash
# One-command reproducible demo: generate fixed-seed inputs, run the kernel
# planning + four acceptance cases, and verify every artifact from disk.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

PYTHON_BIN="${PYTHON:-python3}"
SEED="${SEED:-20261208}"

echo "== ropeway orchestration kernel (seed=${SEED}) =="
"${PYTHON_BIN}" ropeway_kernel.py all --seed "${SEED}"

echo
echo "Artifacts:"
echo "  inputs : outputs/generated/"
echo "  kernel : outputs/kernel/"
echo "  cases  : outputs/cases/"
echo "  report : outputs/verification_report.md"
