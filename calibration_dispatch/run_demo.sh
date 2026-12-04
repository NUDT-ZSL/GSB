#!/usr/bin/env bash
# 一键演示：生成确定性样本 -> 全量派出 -> 追加一致性比对 -> 验收自检 -> 查询示例
# 仅依赖 Python 3 标准库。
set -euo pipefail

cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON:-python3}"

echo "== [1/5] 生成确定性样本（固定种子 ${SEED:-20261205}） =="
"$PYTHON_BIN" sample_generator.py --seed "${SEED:-20261205}"

echo
echo "== [2/5] 派出台全量运行（写出 dispatch_state.json 与 reports/） =="
"$PYTHON_BIN" dispatcher.py run --fresh

echo
echo "== [3/5] 追加事件：局部重算 vs 全量重算比对 =="
"$PYTHON_BIN" dispatcher.py append-check

echo
echo "== [4/5] 验收自检（确定性/合并真值/场景/重启/追加/查询） =="
"$PYTHON_BIN" acceptance_check.py

echo
echo "== [5/5] 查询接口示例：INS-01 第 2 轮 =="
"$PYTHON_BIN" query_interface.py query --instrument INS-01 --round 2

echo
echo "全部完成。HTTP 查询服务可用：python3 query_interface.py serve --port 8791"
