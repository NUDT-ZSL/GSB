#!/usr/bin/env bash
# 一键可重复执行：生成样本 -> 运行评估/拆分/分配/核对 -> 打印报告。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

python3 -m photo_repartition generate
python3 -m photo_repartition run
python3 -m photo_repartition verify
python3 -m photo_repartition report
