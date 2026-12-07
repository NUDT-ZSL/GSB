#!/usr/bin/env bash
# 一键复现：固定种子生成输入 -> 清空 output -> 离线分析 -> 真值核对/误判归因/确定性校验。
# 全程不访问网络、不读取真实录音。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON:-python3}"

if ! "$PYTHON_BIN" -c "import numpy" >/dev/null 2>&1; then
  echo "[run] 缺少 NumPy，先执行环境准备..."
  bash setup_env.sh
fi

export PYTHONPATH="$(pwd)/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONHASHSEED=0

echo "=========================================================="
echo "[1/3] 生成固定种子合成样本与巢口影像巡检时刻表"
echo "=========================================================="
"$PYTHON_BIN" scripts/01_generate_inputs.py

echo "=========================================================="
echo "[2/3] 清空旧输出并运行逐帧分析管线"
echo "=========================================================="
"$PYTHON_BIN" scripts/02_run_pipeline.py

echo "=========================================================="
echo "[3/3] 内嵌真值验收、误判归因与重复运行一致性校验"
echo "=========================================================="
"$PYTHON_BIN" scripts/03_verify.py

echo "=========================================================="
echo "[done] 结果目录: output/"
echo "       人工复核清单: output/review/review_checklist.csv"
echo "       验收报告:     output/verification_report.md"
echo "=========================================================="
