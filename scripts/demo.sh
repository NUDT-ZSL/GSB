#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

DB=demo.db
python3 -c "import os; [os.remove(p) for p in ('$DB', 'ledger.json') if os.path.exists(p)]"

echo "===== 1. 载入样本 ====="
python3 -m reclaim --db "$DB" load samples/normal.json samples/anomaly.json
echo "===== 2. 分析 ====="
python3 -m reclaim --db "$DB" analyze
echo "===== 3. 计划 ====="
python3 -m reclaim --db "$DB" plan
echo "===== 4. 执行（模拟第 2 批后中途失败） ====="
python3 -m reclaim --db "$DB" execute --crash-after 2 || true
echo "===== 5. 重放 ====="
python3 -m reclaim --db "$DB" replay
echo "===== 6. 核验（异常卷的悬空快照引用应被判 FAIL） ====="
python3 -m reclaim --db "$DB" verify || true
echo "===== 7. 账目 ====="
python3 -m reclaim --db "$DB" ledger --out ledger.json
