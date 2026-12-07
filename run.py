#!/usr/bin/env python3
"""根目录便捷入口：无需安装即可运行 recwb CLI。

示例：
    python3 run.py generate --seed 20261208 --out data/sample_seed_20261208
    python3 run.py acceptance
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from recwb.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
