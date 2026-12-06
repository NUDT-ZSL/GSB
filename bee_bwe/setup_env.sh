#!/usr/bin/env bash
# 在 Linux(WSL Ubuntu) 上准备运行环境并安装 NumPy。
# 策略：
#   1) 当前解释器已能 import numpy -> 直接使用（本仓库验证环境即如此）；
#   2) 否则优先创建项目内 .venv 并安装 requirements；
#   3) venv 不可用（如缺 python3-venv/ensurepip）时回退到当前解释器的
#      用户级 pip 安装，并给出 Ubuntu 系统包提示。
set -euo pipefail

cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
RUN_PY="$PYTHON"

echo "使用解释器: $("$PYTHON" -c 'import sys; print(sys.executable)')"

if "$PYTHON" -c "import numpy" >/dev/null 2>&1; then
  echo "NumPy 已就绪: $("$PYTHON" -c 'import numpy; print(numpy.__version__)')"
else
  if [ ! -d ".venv" ]; then
    if "$PYTHON" -m venv .venv >/tmp/bee_venv.log 2>&1; then
      echo "已创建 .venv"
    else
      echo "创建 .venv 失败（详见 /tmp/bee_venv.log）。" >&2
      echo "WSL Ubuntu 可执行: sudo apt-get update && sudo apt-get install -y python3-venv python3-pip" >&2
      echo "回退：使用当前解释器用户级 pip 安装依赖..." >&2
      "$PYTHON" -m pip install --user -r requirements.txt
      "$PYTHON" -c "import numpy; print('numpy', numpy.__version__)"
      "$PYTHON" run_analysis.py selftest
      exit 0
    fi
  fi
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install --upgrade pip
  python -m pip install -r requirements.txt
  python -c "import numpy; print('numpy', numpy.__version__)"
  RUN_PY="$PWD/.venv/bin/python"
fi

"$RUN_PY" run_analysis.py selftest
echo "环境就绪：可运行 bash scripts/run_demo.sh 或 bash scripts/run_tests.sh"
