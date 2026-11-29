#!/usr/bin/env python3
"""工作台入口；无参数启动 tkinter 界面。"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap_local_tk() -> None:
    """直接运行 python3 main.py 时，也补齐本机 Tk 运行库搜索路径。"""
    root = Path(__file__).resolve().parent
    prefix = Path("/home/liang/.feedback/tkprefix")
    library_dir = prefix / "usr" / "lib" / "x86_64-linux-gnu"
    if not library_dir.is_dir():
        return
    current = os.environ.get("LD_LIBRARY_PATH", "")
    if str(library_dir) in current.split(":"):
        return
    os.environ["LD_LIBRARY_PATH"] = str(library_dir) + (":" + current if current else "")
    os.environ.setdefault("TCL_LIBRARY", str(prefix / "usr/share/tcltk/tcl8.6"))
    os.environ.setdefault("TK_LIBRARY", str(prefix / "usr/share/tcltk/tk8.6"))
    fontconfig = root / "fontconfig" / "fonts.conf"
    if fontconfig.exists():
        os.environ.setdefault("FONTCONFIG_FILE", str(fontconfig))
    os.execv(sys.executable, [sys.executable, *sys.argv])


_bootstrap_local_tk()

from ceramic_workbench.cli import main


if __name__ == "__main__":
    sys.exit(main())

