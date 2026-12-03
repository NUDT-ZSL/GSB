#!/usr/bin/env bash
# 仅运行验收核对（读取 artifacts/ 与 data/ground_truth/shift_truth.json）。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"
# shellcheck source=tk_env.sh
source "${SCRIPT_DIR}/tk_env.sh" 2>/dev/null || true
exec "${PYTHON_BIN:-python3}" -m am_transfer.cli verify
