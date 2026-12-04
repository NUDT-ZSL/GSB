#!/usr/bin/env bash
# FoldBench 本机环境准备脚本（WSL Ubuntu）。
# 用法： bash setup_env.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "[1/4] 检查 Python ..."
PY="${PYTHON:-python3}"
"$PY" --version

echo "[2/4] 安装系统 Tkinter 运行库 python3-tk（需要 sudo，若已安装会跳过）..."
if ! "$PY" -c "import tkinter" 2>/dev/null; then
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y python3-tk
  else
    echo "未找到 apt-get，请自行安装 Tkinter（如 dnf install python3-tkinter）。" >&2
    exit 1
  fi
else
  echo "tkinter 已可导入：$("$PY" -c 'import tkinter;print(tkinter.TkVersion)')"
fi

echo "[3/4] 安装 Python 依赖 NumPy / Pillow / pytest ..."
"$PY" -m pip install -r requirements.txt

echo "[4/4] 准备中文字体（优先使用 Windows 字体目录中的 Noto Sans SC，供稿面中文绘制）..."
mkdir -p "$HOME/.local/share/fonts"
FONT_SRC=""
for cand in \
  "/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf" \
  "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf" \
  "/mnt/c/Windows/Fonts/msyh.ttc" \
  "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"; do
  if [ -f "$cand" ]; then FONT_SRC="$cand"; break; fi
done
if [ -n "$FONT_SRC" ]; then
  cp -n "$FONT_SRC" "$HOME/.local/share/fonts/" 2>/dev/null || true
  fc-cache -f "$HOME/.local/share/fonts" >/dev/null 2>&1 || true
  echo "已安装字体：$FONT_SRC"
else
  echo "未找到 CJK 字体，稿面将回退为拉丁字符（界面中文依赖系统字体回退）。"
fi

echo
echo "环境准备完成。自检："
"$PY" main.py verify
echo "启动桌面工作台： $PY main.py"
