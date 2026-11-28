#!/usr/bin/env bash
# 支付清算备份集完整性巡检与修复 —— 本地一键示例
# 仅依赖 Python 3 标准库，无需安装任何第三方包。
set -euo pipefail

ROOT="${ROOT:-localdata}"
SEED="${SEED:-20261129}"
BATCH_ID="batch_seed${SEED}"

cd "$(dirname "$0")"

echo "==> 1/3 生成确定性备份集（块级 CRC32C 清单、纠删码/镜像分片、损坏注入）"
python3 -m payclear_inspect generate --root "$ROOT" --seed "$SEED"

echo
echo "==> 2/3 逐文件巡检、纠删/镜像修复、复检并按批次持久化"
python3 -m payclear_inspect run --root "$ROOT" --batch-id "$BATCH_ID"

echo
echo "==> 3/3 生成完整性审计报告（JSON + 中文文本，统计可由块级记录复算）"
python3 -m payclear_inspect report --root "$ROOT" --batch-id "$BATCH_ID"

echo
echo "文本报告: $ROOT/$BATCH_ID/reports/audit_report.txt"

echo
echo "==> 断点续跑演示：清理后分三段执行，统计与一次性运行一致"
rm -rf "$ROOT"
python3 -m payclear_inspect generate --root "$ROOT" --seed "$SEED"
python3 -m payclear_inspect run --root "$ROOT" --batch-id "$BATCH_ID" \
    --crash-after 3 || true
python3 -m payclear_inspect run --root "$ROOT" --batch-id "$BATCH_ID" \
    --max-files 2
python3 -m payclear_inspect run --root "$ROOT" --batch-id "$BATCH_ID"
python3 -m payclear_inspect report --root "$ROOT" --batch-id "$BATCH_ID"

echo
echo "==> 运行单元与端到端测试"
python3 -m unittest discover -s tests -v
