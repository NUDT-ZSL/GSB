#!/usr/bin/env bash
# 运行全部单元/验收测试（标准库 unittest）。
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -v
