#!/usr/bin/env bash
# 一键：环境检查 -> 全管线运行 -> 验收套件 -> 单元测试 -> 版本/回读演示。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -x "$ROOT/venv/bin/python" ]; then
  PY="$ROOT/venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi

"$PY" run_pipeline.py env
"$PY" run_pipeline.py run
"$PY" run_pipeline.py verify
"$PY" -m unittest discover -s tests -v
"$PY" run_pipeline.py versions
"$PY" run_pipeline.py readback

echo "[run_all] all steps finished. See output/acceptance_report.json"
