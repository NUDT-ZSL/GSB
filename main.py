#!/usr/bin/env python3
"""仓库根目录便捷入口。

示例：
    python3 main.py --config config/kernel.json generate
    python3 main.py --config config/kernel.json run --timeline \\
        --events sample/events.json --reset-db
    python3 main.py --config config/kernel.json compare \\
        --baseline output/baseline_timeline.json --actual output/run_timeline.json

``--config`` 也可以放在子命令之后（cli 入口会统一提取）。
"""

from __future__ import annotations

import sys

from cache_freshness.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
