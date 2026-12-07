#!/usr/bin/env bash
# 一键复现换热站分片回收裁决全流程（仅需 Python 3 标准库）。
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"

echo "== Python 版本 =="
"$PYTHON" --version

echo "== 1/4 生成确定性样本（data/，含内嵌基准与三类样本/策略演进/重提交流） =="
"$PYTHON" run.py generate --data-dir data

echo "== 2/4 主样本端到端裁决（output/sample） =="
"$PYTHON" run.py run --input data/sample --output output/sample --run-id demo-sample-001

echo "== 3/4 验收自检：逐分片基准核对 + 三类样本 + 缺口分支 + 故障定位 =="
"$PYTHON" run.py verify --data-dir data --work-dir output/verify_work --report output/verify_report.json

echo "== 4/4 策略增量等价 + 重新提交版本台账 =="
"$PYTHON" run.py policy-demo --data-dir data --out output/policy_evolution
"$PYTHON" run.py resubmit-demo --data-dir data/resubmit --out output/resubmit

echo "== 单元测试（stdlib unittest） =="
"$PYTHON" -m unittest discover -s tests -v

echo
echo "全部演示完成。关键产物："
echo "  output/sample/run_report.json          主样本完整裁决"
echo "  output/sample/report.md                运维可读报告"
echo "  output/sample/ledger/                  版本化裁决台账"
echo "  output/verify_report.json              验收自检结论"
echo "  output/policy_evolution/              需求6增量等价证据"
echo "  output/resubmit/resubmit_check.json    需求7新旧版本证据"
