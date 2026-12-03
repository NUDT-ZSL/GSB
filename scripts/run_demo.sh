#!/usr/bin/env bash
# 启动 Tkinter 质检员复核台；透传参数，例如：bash scripts/run_demo.sh --selftest
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"
# shellcheck source=tk_env.sh
source "${SCRIPT_DIR}/tk_env.sh"
PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ "$#" -eq 0 ]; then
  exec "${PYTHON_BIN}" -m am_transfer.cli demo
else
  exec "${PYTHON_BIN}" -m am_transfer.cli demo "$@"
fi
