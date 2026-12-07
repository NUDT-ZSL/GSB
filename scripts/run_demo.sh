#!/usr/bin/env bash
# 一键演示：环境检查 -> 验收自检 -> 生成样本 -> 完整运行 -> 回看账目/重试。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON_BIN:-python3}"

echo "========== 1/5 环境检查（含 SQLite 目录可写性） =========="
"$PYTHON_BIN" run.py env-check

echo "========== 2/5 验收自检（15 项，含故障注入定位） =========="
"$PYTHON_BIN" run.py verify

echo "========== 3/5 确定性生成列式卡口块与内嵌预期 =========="
"$PYTHON_BIN" run.py generate --config configs/sample_config.json

echo "========== 4/5 完整流水线（级联/批次/计数/比对/调度/SQLite） =========="
"$PYTHON_BIN" run.py run --config configs/sample_config.json

echo "========== 5/5 分析员回看 =========="
echo "--- 列车-作业阶段计数 ---"
"$PYTHON_BIN" run.py query --kind counts
echo "--- 补传密集阶段 T-003/TURN 逐级收缩账目 ---"
"$PYTHON_BIN" run.py query --kind levels --train T-003 --stage TURN
echo "--- 分片失败与重试范围 ---"
"$PYTHON_BIN" run.py query --kind retries
echo "--- 差异清单（应为无差异） ---"
"$PYTHON_BIN" run.py query --kind diffs

echo "========== 演示完成 =========="
echo "报告: reports/latest_report.json"
echo "数据库: data/gsb_ledger.db"
echo "验收明细: verify_work/verify_report.json 与 ACCEPTANCE.md"
