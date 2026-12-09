#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "[1/4] Python 版本"
python3 --version

echo "[2/4] 单元测试"
python3 -m unittest discover -s tests -v

echo "[3/4] 500 文档五类切分、坐标、错误锚点与四类边界"
python3 -m fabric_stream.cli acceptance \
  --seed 20261209 \
  --ledger-dir artifacts/ledger/acceptance

echo "[4/4] 多档吞吐与峰值 RSS 子进程观测"
python3 -m fabric_stream.cli benchmark \
  --json-out artifacts/bench/performance_report.json \
  --md-out artifacts/bench/performance_report.md

python3 scripts/verify_delivery.py
echo "ACCEPTANCE_OK"
