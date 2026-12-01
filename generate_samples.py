#!/usr/bin/env python3
"""样本生成器约定式入口：等价于 `python -m waterstat.generator`。

示例：`python generate_samples.py --seed 42`
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from waterstat.generator import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
