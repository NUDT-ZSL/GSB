#!/usr/bin/env bash
# 准备 Python 运行环境并安装唯一运行依赖 NumPy。
# 用法: bash setup_env.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"

echo "[1/3] Python 版本: $($PYTHON --version)"

# 优先使用 uv（若可用），其次标准库 venv；都不可用时回退到当前解释器。
if command -v uv >/dev/null 2>&1; then
    echo "[2/3] 使用 uv 创建/复用 .venv ..."
    uv venv .venv --python "$PYTHON" >/dev/null
    echo "[3/3] 使用 uv 安装 NumPy ..."
    if timeout 180 uv pip install --python .venv/bin/python -r requirements.txt; then
        .venv/bin/python -c "import numpy; print('NumPy', numpy.__version__, 'OK')"
        echo "环境就绪（.venv）。运行: .venv/bin/python run_pipeline.py"
        exit 0
    fi
    echo "uv 安装超时或失败，回退到当前 Python 环境校验 NumPy。"
fi

if "$PYTHON" -m venv --help >/dev/null 2>&1 && [ ! -d ".venv" ]; then
    echo "[2/3] 创建虚拟环境 .venv ..."
    if "$PYTHON" -m venv .venv; then
        # shellcheck disable=SC1091
        source .venv/bin/activate
        python -m pip install --upgrade pip
        echo "[3/3] 安装 NumPy ..."
        python -m pip install -r requirements.txt
        python -c "import numpy; print('NumPy', numpy.__version__, 'OK')"
        echo "环境就绪（.venv）。运行: ./run_pipeline.py"
        exit 0
    fi
    echo "venv 创建失败（可能缺少 python3-venv），回退到当前 Python 环境。"
else
    echo "[2/3] 已存在 .venv 或 venv 不可用，使用当前 Python 环境。"
fi

echo "[3/3] 校验/安装 NumPy 到当前解释器 ..."
"$PYTHON" -c "import numpy" 2>/dev/null || "$PYTHON" -m pip install -r requirements.txt
"$PYTHON" -c "import numpy; print('NumPy', numpy.__version__, 'OK')"
echo "环境就绪。运行: ./run_pipeline.py --config configs/default.json"
