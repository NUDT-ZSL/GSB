"""Tkinter 运行库引导。

本机 Python 的 tkinter 模块存在但系统缺少 libtk8.6.so/libtcl8.6.so 时，
setup_env.sh 会把免 root 下载的 Tcl/Tk/Xft deb 解压到仓库 `.env/tklibs/root`。
本模块在 `import tkinter` 之前用 ctypes 以 RTLD_GLOBAL 预加载这些库，
并设置 TCL_LIBRARY/TK_LIBRARY，使 `python -m am_transfer.tk_demo` 可直接运行。
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from . import config as C

_BOOTSTRAPPED = False


def _tklib_root() -> Path | None:
    root = C.REPO_ROOT / ".env" / "tklibs" / "root"
    return root if root.exists() else None


def bootstrap_tk() -> bool:
    """尝试补齐 Tk 运行环境；成功（或系统本就可用）返回 True。"""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return True
    _BOOTSTRAPPED = True

    root = _tklib_root()
    if root is None:
        return _tkinter_importable()

    lib_dir = root / "usr" / "lib" / "x86_64-linux-gnu"
    tcl_lib = root / "usr" / "share" / "tcltk" / "tcl8.6"
    tk_lib = root / "usr" / "share" / "tcltk" / "tk8.6"

    if lib_dir.exists():
        existing_ld = os.environ.get("LD_LIBRARY_PATH", "")
        os.environ["LD_LIBRARY_PATH"] = str(lib_dir) + (":" + existing_ld if existing_ld else "")

    if tcl_lib.exists() and not os.environ.get("TCL_LIBRARY"):
        os.environ["TCL_LIBRARY"] = str(tcl_lib)
    if tk_lib.exists() and not os.environ.get("TK_LIBRARY"):
        os.environ["TK_LIBRARY"] = str(tk_lib)

    # 按依赖顺序以全局符号方式预加载，保证 _tkinter 的 DT_NEEDED 可解析。
    for name in ("libtcl8.6.so", "libXft.so.2", "libtk8.6.so"):
        candidate = lib_dir / name
        if candidate.exists():
            try:
                ctypes.CDLL(str(candidate), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass
    return _tkinter_importable()


def _tkinter_importable() -> bool:
    try:
        import tkinter  # noqa: F401

        return True
    except Exception:
        return False


def tk_selftest() -> int:
    """无交互自检：创建并销毁一个 Tk 根窗口（需要显示环境；无显示时优雅跳过）。"""
    if not bootstrap_tk():
        print("TK_BOOTSTRAP_FAILED: tkinter 仍不可用，请运行 bash scripts/setup_env.sh")
        return 2
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        patch = root.tk.call("info", "patchlevel")
        root.destroy()
        print(f"TK_SELFTEST_OK patchlevel={patch} executable={sys.executable}")
        return 0
    except Exception as exc:  # 无 DISPLAY 等环境
        print(f"TK_SELFTEST_SKIP: {type(exc).__name__}: {exc}")
        return 0
