#!/usr/bin/env python3
"""运行环境自检：确认 Python 版本与 NumPy/soundfile/pytest 可用。"""

import importlib
import sys


def main() -> int:
    print(f"python: {sys.version.split()[0]} ({sys.executable})")
    ok = True
    for module in ("numpy", "soundfile", "pytest"):
        try:
            mod = importlib.import_module(module)
            print(f"  {module}: {getattr(mod, '__version__', 'ok')}")
        except ImportError as exc:
            ok = False
            print(f"  {module}: MISSING ({exc})")
    if not ok:
        print("请运行: python3 -m pip install -r requirements.txt")
        return 1
    print("环境就绪：可运行 python3 render_ritual.py generate && python3 render_ritual.py acceptance")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
