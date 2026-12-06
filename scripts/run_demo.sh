#!/usr/bin/env bash
# 在仓库内固定样本/运行目录上一键执行：生成样本 -> 归档 -> 全量基准 -> 回取 -> 验收。
# 用法：bash scripts/run_demo.sh [额外传给 cli 的参数，例如 --seed 123]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x "${REPO_ROOT}/.venv/bin/python" ]] \
     && "${REPO_ROOT}/.venv/bin/python" -c "import numpy" >/dev/null 2>&1; then
    PYTHON="${REPO_ROOT}/.venv/bin/python"
  else
    PYTHON="python3"
  fi
fi

echo "[run_demo] repo=${REPO_ROOT} python=${PYTHON}"
"${PYTHON}" -m seis_archive.cli run-all "$@"
