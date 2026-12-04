#!/usr/bin/env bash
# 准备 Python 3.11 运行环境（仅标准库，不安装第三方包）。
# 优先使用 uv 安装 CPython 3.11 并创建 .venv；无 uv 时尝试系统 python3.11。
set -euo pipefail

cd "$(dirname "$0")/.."

if command -v uv >/dev/null 2>&1; then
  echo "[setup] 使用 uv 安装 CPython 3.11 ..."
  uv python install 3.11
  uv venv --python 3.11 .venv
  .venv/bin/python --version
  echo "[setup] 完成：后续命令请使用 .venv/bin/python，或直接 make（自动选用 .venv）"
else
  if command -v python3.11 >/dev/null 2>&1; then
    echo "[setup] 未发现 uv，使用系统 $(python3.11 --version)"
    python3.11 -m venv .venv
    .venv/bin/python --version
  else
    echo "[setup] 未找到 uv 或 python3.11；本项目代码兼容 Python 3.11+，" >&2
    echo "        可直接使用 python3 (>=3.11) 运行，或安装 uv: https://docs.astral.sh/uv/" >&2
  fi
fi
