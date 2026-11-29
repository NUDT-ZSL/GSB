#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$ROOT/fontconfig/fonts.conf" ] && [ -z "${FONTCONFIG_FILE:-}" ]; then
  export FONTCONFIG_FILE="$ROOT/fontconfig/fonts.conf"
fi
for PREFIX in "${TK_PREFIX:-}" /home/liang/.feedback/tkprefix "$ROOT/.local/tk"; do
  if [ -n "$PREFIX" ] && [ -d "$PREFIX/usr/lib/x86_64-linux-gnu" ]; then
    export LD_LIBRARY_PATH="$PREFIX/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export TCL_LIBRARY="$PREFIX/usr/share/tcltk/tcl8.6"
    export TK_LIBRARY="$PREFIX/usr/share/tcltk/tk8.6"
    break
  fi
done

python3 - <<'PY'
import os
import sys

print(f"Python: {sys.version.split()[0]}")

try:
    import numpy
    print(f"NumPy: {numpy.__version__}")
except Exception as exc:
    print(f"NumPy: 不可用 ({exc})")

try:
    from PIL import Image
    import PIL
    print(f"Pillow: {PIL.__version__}")
except Exception as exc:
    print(f"Pillow: 不可用 ({exc})")

try:
    import tkinter
    print(f"tkinter: Tk {tkinter.TkVersion}")
    if os.environ.get("DISPLAY"):
        root = tkinter.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        print("Tk 显示连接: 正常")
    else:
        print("Tk 显示连接: 未设置 DISPLAY（CLI 仍可运行）")
except Exception as exc:
    print(f"tkinter: 不可用 ({exc})")
    print("Ubuntu/WSL 可执行：sudo apt-get install python3-tk")
PY

