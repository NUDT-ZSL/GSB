#!/usr/bin/env python3
"""根目录命令行包装：实际实现见 ``assoc_compress.cli``。

示例：
    python3 run_pipeline.py --seed 20261202
    python3 -m assoc_compress --seed 20261202
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from assoc_compress.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
