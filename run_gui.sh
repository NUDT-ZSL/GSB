#!/usr/bin/env bash
# 交互界面入口（Tkinter）。若批处理结果不存在会先在后台运行同一配置的批处理。
set -euo pipefail
cd "$(dirname "$0")"
source scripts/_env.sh

if [ ! -f output/sample_batch/reports/run_summary.json ]; then
  echo "未发现批处理结果，先执行生成与批处理..."
  "$PY" -m orevision.cli generate --config config/default.json
  "$PY" -m orevision.cli batch --config config/default.json --dataset sample
fi

exec "$PY" -m orevision.cli gui --config config/default.json "$@"
