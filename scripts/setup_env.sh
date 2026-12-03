#!/usr/bin/env bash
# 准备本机运行环境：NumPy / scikit-learn / scipy 与可用的 Tkinter。
# 无需 root：当系统缺少 libtk8.6/libtcl8.6 时，用 apt-get download 拉取 deb
# 并解压到仓库 .env/tklibs，再由 scripts/tk_env.sh 与 am_transfer/tk_bootstrap.py 加载。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

PYTHON_BIN="${PYTHON_BIN:-python3}"
echo "[setup] 使用解释器: $(${PYTHON_BIN} -c 'import sys; print(sys.executable)')"

# 1) Python 数值/ML 依赖
if ! "${PYTHON_BIN}" - <<'PY'
import numpy, sklearn, scipy  # noqa: F401
PY
then
  echo "[setup] 安装 numpy / scikit-learn / scipy ..."
  "${PYTHON_BIN}" -m pip install --disable-pip-version-check -r requirements.txt
else
  echo "[setup] numpy / scikit-learn / scipy 已就绪"
fi

# 2) Tkinter 运行库
TK_OK=0
if "${PYTHON_BIN}" -c "import tkinter" 2>/dev/null; then
  TK_OK=1
  echo "[setup] 系统 tkinter 可直接导入"
fi

if [ "${TK_OK}" -eq 0 ]; then
  if command -v apt-get >/dev/null 2>&1; then
    echo "[setup] 系统 tkinter 不可用，尝试免 root 下载 Tcl/Tk/Xft deb ..."
    mkdir -p .env/tklibs/debs .env/tklibs/root
    ( cd .env/tklibs/debs && apt-get download libtk8.6 libtcl8.6 libxft2 ) || true
    for deb in .env/tklibs/debs/*.deb; do
      [ -e "${deb}" ] && dpkg-deb -x "${deb}" .env/tklibs/root
    done
  fi
  # 仓库内引导（ctypes 预加载 + TCL/TK_LIBRARY）
  if "${PYTHON_BIN}" -m am_transfer.cli demo --check; then
    TK_OK=1
    echo "[setup] 本地 Tk 运行库引导成功"
  else
    echo "[setup] 警告：本地 Tk 引导失败；如有 sudo 可执行: sudo apt-get install -y python3-tk"
  fi
fi

# 2.5) 安装 site-packages 启动钩子，使任意 python3 调用都能直接 import tkinter
SP_DIR="$("${PYTHON_BIN}" -c 'import site; print(site.getsitepackages()[0])' 2>/dev/null || true)"
if [ -n "${SP_DIR}" ] && [ -w "${SP_DIR}" ]; then
  cat > "${SP_DIR}/am_tk_boot.py" <<EOF
"""由 scripts/setup_env.sh 生成：预加载本工作区免 root 的 Tcl/Tk 运行库。"""
import ctypes, os
from pathlib import Path
_TK_ROOT = Path("${ROOT_DIR}/.env/tklibs/root")
def _bootstrap():
    lib_dir = _TK_ROOT / "usr" / "lib" / "x86_64-linux-gnu"
    if not lib_dir.exists():
        return
    os.environ.setdefault("TCL_LIBRARY", str(_TK_ROOT / "usr" / "share" / "tcltk" / "tcl8.6"))
    os.environ.setdefault("TK_LIBRARY", str(_TK_ROOT / "usr" / "share" / "tcltk" / "tk8.6"))
    for name in ("libtcl8.6.so", "libXft.so.2", "libtk8.6.so"):
        p = lib_dir / name
        if p.exists():
            try:
                ctypes.CDLL(str(p), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass
try:
    _bootstrap()
except Exception:
    pass
EOF
  echo "import am_tk_boot" > "${SP_DIR}/zz_am_tk_boot.pth"
  echo "[setup] 已安装 Tk 启动钩子到 ${SP_DIR}"
fi

# 3) 中文字体（避免 Tk 界面中文显示为方框）
if command -v fc-list >/dev/null 2>&1 && [ "$(fc-list :lang=zh 2>/dev/null | wc -l)" -eq 0 ]; then
  echo "[setup] 未检测到中文字体，免 root 安装文泉驿微米黑到用户字体目录 ..."
  mkdir -p .env/fonts/debs "${HOME}/.local/share/fonts"
  ( cd .env/fonts/debs && apt-get download fonts-wqy-microhei ) || true
  if ls .env/fonts/debs/*.deb >/dev/null 2>&1; then
    for deb in .env/fonts/debs/*.deb; do dpkg-deb -x "${deb}" .env/fonts/root; done
    find .env/fonts/root -name 'wqy-microhei.ttc' -exec cp {} "${HOME}/.local/share/fonts/" \; 2>/dev/null || true
    command -v fc-cache >/dev/null 2>&1 && fc-cache -f "${HOME}/.local/share/fonts" >/dev/null 2>&1 || true
  fi
fi

# 4) 最终自检
echo "[setup] 运行环境自检 ..."
"${PYTHON_BIN}" - <<'PY'
import numpy as np
import sklearn
import scipy
print(f"[setup] numpy={np.__version__} sklearn={sklearn.__version__} scipy={scipy.__version__}")
from am_transfer.tk_bootstrap import bootstrap_tk
print("[setup] tkinter bootstrap:", "OK" if bootstrap_tk() else "UNAVAILABLE(仅影响交互演示)")
PY

echo "[setup] 完成。常用命令："
echo "  bash run.sh                 # 生成样本+全流程+独立对照+验收（一键复核）"
echo "  bash scripts/run_demo.sh    # 启动 Tkinter 质检员复核台"
echo "  python3 -m am_transfer.cli verify   # 仅运行验收核对"
