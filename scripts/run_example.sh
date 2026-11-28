#!/usr/bin/env bash
# 使用仓库内虚拟环境跑通完整归档流水线。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -x ".venv/bin/python" ]]; then
  echo "未找到 .venv，请先按 README 创建虚拟环境并安装依赖" >&2
  exit 1
fi

.venv/bin/python -m dental_archive.cli run --config configs/example.json
