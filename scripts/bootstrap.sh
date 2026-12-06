#!/usr/bin/env bash
# 准备本机 Python 运行环境：创建 .venv 并安装 NumPy（sqlite3 为标准库，无需安装）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

PYTHON_BIN="${PYTHON:-python3}"
echo "[bootstrap] 使用 ${PYTHON_BIN} ($(${PYTHON_BIN} --version 2>&1))"

# 优先创建仓库内 .venv；若基础解释器缺少 ensurepip（部分精简 Python 构建），
# 则回退到当前解释器直接安装依赖（NumPy 已随反馈环境提供时 pip 会判定满足）。
VENV_OK=0
if [[ ! -d "${REPO_ROOT}/.venv" ]]; then
  if "${PYTHON_BIN}" -m venv "${REPO_ROOT}/.venv" 2>/tmp/gsb-venv.err; then
    if "${REPO_ROOT}/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
      VENV_OK=1
    fi
  fi
fi

if [[ "${VENV_OK}" == "1" ]]; then
  echo "[bootstrap] 已创建 .venv，安装依赖..."
  "${REPO_ROOT}/.venv/bin/python" -m pip install --upgrade pip
  "${REPO_ROOT}/.venv/bin/python" -m pip install -r "${REPO_ROOT}/requirements.txt"
  CHECK_PY="${REPO_ROOT}/.venv/bin/python"
else
  echo "[bootstrap] venv 不可用（见 /tmp/gsb-venv.err），回退到 ${PYTHON_BIN} 安装依赖"
  "${PYTHON_BIN}" -m pip install -r "${REPO_ROOT}/requirements.txt"
  CHECK_PY="${PYTHON_BIN}"
fi

"${CHECK_PY}" -c "import numpy, sqlite3; print('numpy', numpy.__version__, '| sqlite', sqlite3.sqlite_version)"
"${CHECK_PY}" -m pytest --version 2>/dev/null || echo "[bootstrap] 提示：pytest 未安装，可用 python -m unittest 运行测试"
echo "[bootstrap] 完成。运行演示：bash scripts/run_demo.sh"
