#!/usr/bin/env python3
"""约定式根入口：`python main.py` 等价于 `python run_pipeline.py all`。

也支持透传子命令，例如 `python main.py audit`、`python main.py generate`。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from waterstat.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["all"]))
