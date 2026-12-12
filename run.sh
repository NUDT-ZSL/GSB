#!/usr/bin/env bash
# 离线一键运行：自动选择具备 numpy/soundfile 的 Python。
set -euo pipefail
cd "$(dirname "$0")"
for PY in "${PYTHON:-}" /home/liang/.feedback/python-base/bin/python3 python3; do
  if [ -n "$PY" ] && "$PY" -c "import numpy, soundfile" 2>/dev/null; then
    exec "$PY" main.py "$@"
  fi
done
echo "未找到具备 numpy 与 soundfile 的 Python 解释器" >&2
exit 3
