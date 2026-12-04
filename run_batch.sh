#!/usr/bin/env bash
# 无界面批处理入口：生成固定种子数据 -> 合法样例批处理 -> 故障注入样例批处理
# -> 暗角参数变更局部/全量重算比对 -> 验收核对。
# 同一 config/default.json 同时供 GUI 使用，批处理结果用于核对。
set -euo pipefail

cd "$(dirname "$0")"
source scripts/_env.sh

mkdir -p output/logs

echo "== [1/5] 环境检查 =="
bash scripts/setup_env.sh

echo "== [2/5] 生成固定种子样本（clean + faulty） =="
"$PY" -m orevision.cli generate --config config/default.json 2>&1 | tee output/logs/generate.log

echo "== [3/5] 批处理：合法样例 data/sample =="
"$PY" -m orevision.cli batch --config config/default.json --dataset sample \
  2> output/logs/batch_sample.stderr.log | tee output/logs/batch_sample.stdout.log

echo "== [4/5] 批处理：故障注入 data/faulty（验证 E_INPUT/E_FIT/E_FLAT/失败清单） =="
"$PY" -m orevision.cli batch --config config/default.json --dataset faulty \
  2> output/logs/batch_faulty.stderr.log | tee output/logs/batch_faulty.stdout.log || true

echo "== [5/5] 暗角参数变更事件：局部 vs 全量重算 + 验收 =="
"$PY" -m orevision.cli event --config config/default.json \
  --event events/vignette_change_demo.json 2> output/logs/event.stderr.log | tee output/logs/event.stdout.log
"$PY" -m orevision.cli verify --config config/default.json 2> output/logs/verify.stderr.log | tee output/logs/verify.stdout.log

echo "全部完成。关键产物："
echo "  output/sample_batch/reports/run_summary.json"
echo "  output/sample_batch/reports/acceptance_report.json"
echo "  output/faulty_batch/reports/failed_frames.csv"
echo "  output/event_demo/recompute_diff.json"
