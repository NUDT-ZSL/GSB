#!/usr/bin/env python3
"""题目固定种子样本生成器入口（等价于 ``python3 -m gsb.cli generate``）。

运行后在 ``./data`` 产出三类来源 JSONL、``catalog.json``、``truth.json`` 与
``MANIFEST.json``；固定种子 20261202，重复运行逐字节一致。仅使用标准库。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gsb.generator import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
