#!/usr/bin/env bash
# 让本机 Python 的 tkinter 能加载免 root 解压在 .env/tklibs 下的 Tcl/Tk 运行库。
# 由 run.sh / run_demo.sh source；若系统已装 python3-tk 且库在标准路径，此脚本为空操作。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TK_ROOT="${ROOT_DIR}/.env/tklibs/root"

if [ -d "${TK_ROOT}/usr/lib/x86_64-linux-gnu" ]; then
  export LD_LIBRARY_PATH="${TK_ROOT}/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
fi
if [ -d "${TK_ROOT}/usr/share/tcltk/tcl8.6" ]; then
  export TCL_LIBRARY="${TK_ROOT}/usr/share/tcltk/tcl8.6"
fi
if [ -d "${TK_ROOT}/usr/share/tcltk/tk8.6" ]; then
  export TK_LIBRARY="${TK_ROOT}/usr/share/tcltk/tk8.6"
fi

# 本地免 root 安装的中文字体（文泉驿微米黑）所在用户字体目录通常已被 fontconfig 收录；
# 这里仅保证 HOME 下字体缓存可用。
if [ -d "${HOME}/.local/share/fonts" ]; then
  export XDG_DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
fi
