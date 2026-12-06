#!/usr/bin/env bash
# 一键复现：生成事件 -> 主样本导入 -> 跨族回滚样本 -> 独立验收 -> 单元测试 -> 版本回看
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
SEED="${SEED:-20261207}"

echo "== 1. 生成种子事件流 =="
"$PYTHON" generate_events.py --seed "$SEED"

echo "== 2. 主样本：延迟校验 + 族级部分提交 + 版本 v1/v2 =="
"$PYTHON" run_import.py --scenario main --seed "$SEED"

echo "== 3. 跨族冲突样本：整体回滚、不消耗版本号 =="
"$PYTHON" run_import.py --scenario cross-rollback --seed "$SEED"

echo "== 4. 按版本号回看适配关系（v1 / v2） =="
"$PYTHON" view_version.py --run output/run_main --version 1 --table fitments
"$PYTHON" view_version.py --run output/run_main --version 2 --table fitments

echo "== 5. 独立完整性复算与验收 =="
"$PYTHON" verify_run.py --seed "$SEED"

echo "== 6. 单元/集成测试 =="
"$PYTHON" -m unittest discover -s tests -v

echo "全部流程完成。产物位于 output/run_main 与 output/run_full_rollback。"
