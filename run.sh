#!/usr/bin/env bash
# 一键运行：环境检查 → 确定性样本 → 迁移管线(需求1-7) → 独立对照(需求8) → 验收。
# 用法:
#   bash run.sh              # 等价于 python -m am_transfer.cli all
#   bash run.sh verify       # 仅验收
#   bash run.sh demo         # 启动 Tkinter 复核台
#   bash run.sh pipeline     # 仅跑管线
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT_DIR}"

# shellcheck source=scripts/tk_env.sh
if [ -f "${ROOT_DIR}/scripts/tk_env.sh" ]; then
  # shellcheck disable=SC1091
  source "${ROOT_DIR}/scripts/tk_env.sh"
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ "${1:-all}" = "all" ] && [ ! -f "${ROOT_DIR}/.env/.setup_done" ]; then
  echo "[run] 首次运行，执行环境准备 ..."
  bash "${ROOT_DIR}/scripts/setup_env.sh"
  mkdir -p "${ROOT_DIR}/.env" && touch "${ROOT_DIR}/.env/.setup_done"
fi

exec "${PYTHON_BIN}" -m am_transfer.cli "${@:-all}"
