#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# WSL 下让 Tk/Xft 能发现 Windows 中文字体，避免界面中文显示为方框。
if [ -f "$ROOT/fontconfig/fonts.conf" ] && [ -z "${FONTCONFIG_FILE:-}" ]; then
  export FONTCONFIG_FILE="$ROOT/fontconfig/fonts.conf"
fi

# 本机反馈环境把 Tk 运行库放在用户前缀中；标准 apt 安装环境下会自动跳过。
for PREFIX in "${TK_PREFIX:-}" /home/liang/.feedback/tkprefix "$ROOT/.local/tk"; do
  if [ -n "$PREFIX" ] && [ -d "$PREFIX/usr/lib/x86_64-linux-gnu" ]; then
    export LD_LIBRARY_PATH="$PREFIX/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export TCL_LIBRARY="$PREFIX/usr/share/tcltk/tcl8.6"
    export TK_LIBRARY="$PREFIX/usr/share/tcltk/tk8.6"
    break
  fi
done

exec python3 "$ROOT/main.py" "$@"

