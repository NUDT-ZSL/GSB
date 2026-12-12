#!/usr/bin/env bash
# 一键复现：生成数据 -> 整批处理 -> 验收评估
set -euo pipefail
cd "$(dirname "$0")"
python3 -m src.generate_data
python3 -m src.pipeline
python3 -m src.evaluate
