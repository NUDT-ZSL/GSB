#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

python3 generate_samples.py
python3 run_demo.py
python3 acceptance_check.py
python3 -m unittest discover -s tests -v

echo "全部生成、重复一致性、验收断言与单元测试均已完成。"
