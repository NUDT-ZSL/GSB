#!/usr/bin/env bash
# 一键可重复运行：重建固定种子数据 -> 四个 CLI 动作 -> 独立验收 -> 单元测试。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

PYTHON="${PYTHON:-python3}"

echo "=================================================================="
echo " 赛艇训练抢占恢复内核 - 全流程演示"
echo " Python: $($PYTHON --version 2>&1)  工作目录: $(pwd)"
echo "=================================================================="

echo; echo "[0/6] 生成固定种子数据（样本流/分片索引/事件/账本）"
"$PYTHON" -m rowing_kernel.fixtures

echo; echo "[1/6] 动作一：位点解析 sites"
"$PYTHON" -m rowing_kernel.cli sites

echo; echo "[2/6] 动作二+七：恢复推导与运维报告 recover"
"$PYTHON" -m rowing_kernel.cli recover

echo; echo "[3/6] 动作四：账本核验 ledger"
"$PYTHON" -m rowing_kernel.cli ledger

echo; echo "[4/6] 动作八：续训比对 compare"
"$PYTHON" -m rowing_kernel.cli compare

echo; echo "[5/6] 独立位点计算器验收（tools/acceptance_check.py）"
"$PYTHON" tools/acceptance_check.py

echo; echo "[6/6] 单元测试（unittest）"
"$PYTHON" -m unittest discover -s tests

echo; echo "=================================================================="
echo " 全流程完成。关键产物："
echo "   out/sites.json / out/sites.csv        消费位点清单"
echo "   out/recovery_report.md / .json        运维续训恢复报告"
echo "   out/ledger_diff.json                  账本差集与分歧定位"
echo "   out/resume_compare.md / .json         续训段逐键比对"
echo "=================================================================="
