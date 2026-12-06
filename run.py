#!/usr/bin/env python3
"""仓库根目录便捷入口：自动把 ``src`` 加入导入路径。

用法::

    python3 run.py verify
    python3 run.py run -b DEMO-BATCH-01 -v
    python3 run.py generate-all
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dairy_lab.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
