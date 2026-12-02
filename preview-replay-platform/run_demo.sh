#!/usr/bin/env bash
# 一键演示：环境自检 -> 配置校验 -> 负载生成 -> 全量回放 -> 诊断查询 -> 验收测试
# 仅依赖 Python 3 标准库；若项目内 .venv 可用则优先使用。
set -euo pipefail
cd "$(dirname "$0")"

if [ -x .venv/bin/python ] && .venv/bin/python -c "import json, random, heapq" 2>/dev/null; then
  PY=.venv/bin/python
else
  PY=python3
fi
echo "==> Python 解释器: $($PY --version 2>&1) ($PY)"

echo "==> [1/5] 启动校验（配置 + 注入脚本）"
$PY -m preview_replay.cli validate --config config/replay_config.json

echo "==> [2/5] 固定种子生成请求负载（outputs/requests.json）"
$PY -m preview_replay.cli generate --config config/replay_config.json --out outputs/requests.json

echo "==> [3/5] 影子 + 基线双版本回放与全部分析（outputs/）"
$PY -m preview_replay.cli replay --config config/replay_config.json --out-dir outputs

echo "==> [4/5] JSON 诊断视图示例（结果写入 outputs/query_*.json）"
$PY -m preview_replay.cli query --out-dir outputs --request-id REQ-PROBE-PROD-01 \
  --view all --out outputs/query_request_prod_01.json
$PY -m preview_replay.cli query --out-dir outputs --instance shadow-b \
  --view traces --out outputs/query_shadow_b_traces.json
$PY -m preview_replay.cli query --out-dir outputs --channel channel_south_print \
  --view landing --out outputs/query_south_landing.json
$PY -m preview_replay.cli query --out-dir outputs --instance shadow-b \
  --view violations --out outputs/query_shadow_b_violations.json
echo "    查询产物: outputs/query_request_prod_01.json / query_shadow_b_traces.json /"
echo "             query_south_landing.json / query_shadow_b_violations.json"

echo "==> [5/5] 单元测试 + 56 项端到端验收"
$PY -m unittest discover -s tests
$PY tests/acceptance_check.py

echo "==> 完成。人类可读报告: outputs/summary.md；机器报告: outputs/report.json"
