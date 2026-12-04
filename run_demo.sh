#!/usr/bin/env bash
# GSB 聚合链路内核 —— 本机反复运行的端到端演练入口。
# 流程：单元测试 -> 独立验收（含哈希参考/迁移/故障/整形核对）
#       -> 装载建账 -> 渲染映射 -> 最小迁移 -> 故障演练 -> 整形与查询。
# 账本固定写入仓库工作目录 gsb_ledger.db；结构化结果写入 reports/。
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
mkdir -p reports

echo "== [1/7] 单元测试 (unittest) =="
"$PY" -m unittest discover -s tests -v

echo "== [2/7] 独立验收脚本 (tools/verify_acceptance.py) =="
"$PY" tools/verify_acceptance.py

echo "== [3/7] 装载 + 校验 + 初始哈希映射 + 建账 (load --reset) =="
"$PY" main.py load --reset --json > reports/load_report.json

echo "== [4/7] 渲染哈希区间与逐流映射 =="
"$PY" main.py render --json > reports/mapping_report.json
"$PY" main.py render --member L-01 > reports/render_member_L01.txt
"$PY" main.py render --stream S-2026-007 > reports/render_stream_S2026007.txt

echo "== [5/7] 超阈值最小迁移搜索与执行 (migrate) =="
"$PY" main.py migrate --json > reports/migration_report.json

echo "== [6/7] 故障演练 + 健康权重重映射 + 恢复待回迁 (fault) =="
"$PY" main.py fault --json > reports/fault_report.json

echo "== [7/7] 令牌桶整形统计 + 历史查询 (shaping/query) =="
"$PY" main.py shaping --json > reports/shaping_report.json
"$PY" main.py query --stream S-2026-003 --json > reports/query_stream_S2026003.json
"$PY" main.py query --member L-02 --json > reports/query_member_L02.json
"$PY" main.py query --member L-02 > reports/query_member_L02.txt

echo
echo "演练完成。"
echo "  SQLite 账本: $(pwd)/gsb_ledger.db"
echo "  结构化报告: $(pwd)/reports/"
echo "  复核入口: python3 main.py query --stream <流标识> 或 --member <链路标识> --json"
