#!/usr/bin/env python3
"""建材再利用检测站资料交接门禁流水线入口。

用法：
  python3 station_pipeline.py run --seed 42 \
      --config config/thresholds.json \
      --snapshot output/snapshot.json
  python3 station_pipeline.py verify
  python3 station_pipeline.py restore

不带子命令时等价于 ``run``，因此也可以直接：
  python3 station_pipeline.py --seed 42 --config config/thresholds.json --snapshot output/snapshot.json

仅依赖 Python 3 标准库（sqlite3 / json / argparse / random / dataclasses ...）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from station_core.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
