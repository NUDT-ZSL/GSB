from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from types import ModuleType

from .paths import VENDOR_TK_RUNTIME

LIBRARY_ORDER = [
    "libbrotlicommon.so.1",
    "libbrotlidec.so.1",
    "libpng16.so.16",
    "libfreetype.so.6",
    "libfontconfig.so.1",
    "libuuid.so.1",
    "libXau.so.6",
    "libXdmcp.so.6",
    "libxcb.so.1",
    "libX11.so.6",
    "libXrender.so.1",
    "libXext.so.6",
    "libXft.so.2",
    "libtcl8.6.so",
    "libtk8.6.so",
]


def _import_tkinter() -> ModuleType | None:
    try:
        import tkinter
    except Exception:
        return None
    return tkinter


def _preload_vendor_libraries(library_dir: Path) -> None:
    for library_name in LIBRARY_ORDER:
        library_path = library_dir / library_name
        if library_path.exists():
            ctypes.CDLL(str(library_path), mode=os.RTLD_GLOBAL)

    for library_path in sorted(library_dir.glob("*.so*")):
        if library_path.name in LIBRARY_ORDER or library_path.is_symlink():
            continue
        try:
            ctypes.CDLL(str(library_path), mode=os.RTLD_GLOBAL)
        except OSError:
            continue


def bootstrap_tkinter() -> ModuleType:
    """Return an importable tkinter module, using system or vendored Tk."""
    runtime = Path(VENDOR_TK_RUNTIME)
    xdg_data = runtime / "xdg-data"
    if xdg_data.is_dir():
        os.environ.setdefault("XDG_DATA_HOME", str(xdg_data))

    system_tk = _import_tkinter()
    if system_tk is not None:
        return system_tk

    library_dir = runtime / "lib"
    python_dir = runtime / "python"
    dynload_dir = python_dir / "lib-dynload"
    if not library_dir.is_dir() or not python_dir.is_dir():
        raise RuntimeError(
            "未找到可用的 tkinter，且项目内 vendor/tk-runtime 不完整。"
            "请在 Ubuntu 执行 `sudo apt-get update && sudo apt-get install -y python3-tk`，"
            "或运行 scripts/install_tk.sh。"
        )

    os.environ["TCL_LIBRARY"] = str(runtime / "tcltk" / "tcl8.6")
    os.environ["TK_LIBRARY"] = str(runtime / "tcltk" / "tk8.6")
    os.environ["LD_LIBRARY_PATH"] = str(library_dir) + os.pathsep + os.environ.get("LD_LIBRARY_PATH", "")

    for path in (str(dynload_dir), str(python_dir)):
        if path not in sys.path:
            sys.path.insert(0, path)

    _preload_vendor_libraries(library_dir)
    tkinter = _import_tkinter()
    if tkinter is None:
        raise RuntimeError("已尝试加载 vendor/tk-runtime，但 tkinter 仍不可用；请安装系统 python3-tk。")
    return tkinter
