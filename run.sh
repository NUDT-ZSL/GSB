#!/usr/bin/env bash
# 统一运行入口: ./run.sh <command> [args...]
# 例: ./run.sh all
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PY=""
if [ -x "$ROOT/.venv/bin/python" ] && "$ROOT/.venv/bin/python" -c 'import numpy' 2>/dev/null; then
  PY="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1 && python3 -c 'import numpy' 2>/dev/null; then
  PY="$(command -v python3)"
else
  echo "[run] 未找到含 NumPy 的 Python，请先执行 bash setup_env.sh" >&2
  exit 2
fi

exec "$PY" "$ROOT/run.py" "$@"
