#!/usr/bin/env python3
from __future__ import annotations

import sys


def main() -> int:
    print(f"Python {sys.version}")
    try:
        import numpy as np
        import PIL
    except ImportError as exc:
        print(f"缺少依赖：{exc}")
        print("请运行：python3 -m pip install -r requirements.txt")
        return 1
    print(f"NumPy {np.__version__}")
    print(f"Pillow {PIL.__version__}")
    print("环境检查通过：可离线运行 landscape_texture 管线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
