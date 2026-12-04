# 被各入口脚本 source：解析一个具备 numpy/Pillow/tkinter 的 Python 解释器。
# 允许通过 PYTHON 环境变量显式覆盖。
resolve_python() {
  local candidate="${PYTHON:-python3}"
  if "$candidate" -c "import numpy, PIL, tkinter" >/dev/null 2>&1; then
    PY="$candidate"
    return 0
  fi
  if [ -x /home/liang/.feedback/python-base/bin/python3 ]; then
    PY=/home/liang/.feedback/python-base/bin/python3
    if "$PY" -c "import numpy, PIL, tkinter" >/dev/null 2>&1; then
      return 0
    fi
  fi
  PY="$candidate"
  echo "WARN: $PY 缺少 numpy/Pillow/tkinter；请先运行 bash scripts/setup_env.sh" >&2
}
resolve_python
