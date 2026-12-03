#!/usr/bin/env bash
# 工作区根目录便捷入口：转发到 phase_exp_operator/run.py。
# 用法: ./phase_exp.sh generate | validate | benchmark | run ... | query-edge ...
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR/phase_exp_operator"

if [[ ! -f "$PROJECT_DIR/run.py" ]]; then
  echo "未找到项目入口: $PROJECT_DIR/run.py" >&2
  exit 2
fi

cd "$PROJECT_DIR"
exec python run.py "$@"
