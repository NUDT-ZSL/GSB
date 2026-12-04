#!/usr/bin/env bash
# 可反复运行的主流水线：环境检查 -> 固定种子生成样本 -> 分层处理 -> 误差清单 -> 核心验收。
set -euo pipefail
cd "$(dirname "$0")"

./setup_env.sh
./run.sh generate
./run.sh process
./run.sh report
./run.sh verify --core

echo
echo "[run_all] 主流水线完成。"
echo "[run_all] 管理员复核裁决演示见 ./run_review_demo.sh（生成裁决台账与检索库准入）。"
echo "[run_all] 回看看板: output/dashboard.html；验收报告: output/verify/acceptance_report.md"
