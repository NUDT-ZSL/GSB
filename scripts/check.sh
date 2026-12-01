#!/usr/bin/env bash
# Full local acceptance: regenerate fixtures, run the independent-reference
# self-check and the complete unittest suite.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

echo "== 1/3 生成确定性样本 =="
python3 tests/make_samples.py

echo "== 2/3 验收自检（独立参考 + E_GRAD 演练 + 边界夹取） =="
python3 -m dentalpool.cli verify

echo "== 3/3 单元/端到端测试 =="
python3 -m unittest discover -s tests -v
