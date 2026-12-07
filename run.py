#!/usr/bin/env python3
"""仓库根目录可执行入口：自动把 ``src`` 加入导入路径。

用法::

    python3 run.py env-check
    python3 run.py generate --config configs/sample_config.json
    python3 run.py run --config configs/sample_config.json
    python3 run.py verify
    python3 run.py query --kind counts
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ckpt_cascade.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
