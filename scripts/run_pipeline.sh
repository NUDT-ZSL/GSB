#!/usr/bin/env bash
# 皮影数字彩排一键流水线：生成固定种子样本 -> 全量复核 -> 诊断视图 -> 测试 -> 独立验收
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON:-python3}"

echo "==> [0/5] Python 环境与 NumPy 检查"
 "$PYTHON_BIN" -c "import sys, numpy; print('python:', sys.version.split()[0]); print('numpy:', numpy.__version__)"
if ! "$PYTHON_BIN" -c "import matplotlib, PIL, pytest" 2>/dev/null; then
  echo "缺少依赖，安装 requirements.txt ..."
  "$PYTHON_BIN" -m pip install -r requirements.txt
fi
"$PYTHON_BIN" -c "import numpy, matplotlib, PIL, pytest; print('依赖检查通过：numpy/matplotlib/Pillow/pytest')"

echo "==> [1/5] 生成固定种子样本"
"$PYTHON_BIN" -m shadow_rehearsal generate

echo "==> [2/5] 运行完整复核（骨骼摘要/越限裁决/轮廓/声誉/档位/增量核对）"
"$PYTHON_BIN" -m shadow_rehearsal run

echo "==> [3/5] 读取产物渲染诊断视图"
"$PYTHON_BIN" -m shadow_rehearsal diagnose

echo "==> [4/5] 运行 pytest 测试"
"$PYTHON_BIN" -m pytest -q

echo "==> [5/5] 独立验收核对"
"$PYTHON_BIN" scripts/verify_acceptance.py

echo "全部流水线完成。产物见 output/，诊断视图 output/diagnostic_view.png 与 output/diagnostic_report.md"
