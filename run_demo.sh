#!/usr/bin/env bash
# 边缘观测网络自适应采样裁决 —— 一键复现演示（Linux/WSL Ubuntu，仅需 Python 3 标准库）。
# 顺序：固定种子造数 → 默认路径裁决（v1 快照）→ 紧预算调整场景（v2 快照）
#       → 版本比对（含状态翻转）→ E_VER 演示 → 验收核对 → 单元测试。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON="${PYTHON:-python3}"

echo "== [0/7] Python 环境 =="
"$PYTHON" --version

echo "== [1/7] 固定种子样本构造（seed=20260601，可逐字节复现） =="
"$PYTHON" make_sample.py

echo "== [2/7] 默认配置执行采样裁决与守恒比对（快照 v1） =="
"$PYTHON" run_sampling.py run --version 1 --tag default-adaptive

echo "== [3/7] 调整场景：预算系数 0.55（快照 v2，输出到 outputs/stress） =="
"$PYTHON" run_sampling.py run --config config/sampling_config_stress.json \
    --version 2 --tag stress-budget-scale-055

echo "== [4/7] 载入 v1/v2 逐站点逐类型比对 =="
"$PYTHON" run_sampling.py compare \
    --old outputs/snapshots/snapshot_v001.json \
    --new outputs/snapshots/snapshot_v002.json \
    --out outputs/snapshot_compare_v1_v2.json

echo "== [5/7] E_VER（同版本号不同内容）演示 =="
"$PYTHON" run_sampling.py ever-demo

echo "== [6/7] 以构造器内嵌真值执行验收核对 =="
"$PYTHON" run_sampling.py verify

echo "== [7/7] 单元/端到端测试 =="
"$PYTHON" -m unittest discover -s tests -v

echo
echo "全部完成。关键产物："
echo "  outputs/sampling_report.json        完整裁决报告（分层/分配/仲裁/折算/诊断/发现）"
echo "  outputs/diagnostic_view.md|.json    逐站点诊断视图（站点+类型稳定排序）"
echo "  outputs/unreconstructable.json      不可重建清单（可回溯触发事件）"
echo "  outputs/findings.json               E_SITE/E_BUDGET/E_ARB/E_DIAG 记录"
echo "  outputs/acceptance_report.json      验收恒等式核对结果"
echo "  outputs/burst_recovery.json         突发片段自适应 vs 旧统一采样恢复对照"
echo "  outputs/legacy_comparison.json      统一低采样 k=10 基线对照"
echo "  outputs/snapshots/snapshot_v001.json / v002.json"
echo "  outputs/snapshot_compare_v1_v2.json / outputs/snapshot_compare_ever.json"
