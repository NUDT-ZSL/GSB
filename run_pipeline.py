#!/usr/bin/env python3
"""根目录入口：默认执行完整流程（生成样本 + 迁移管线 + 独立对照 + 验收）。

用法：
  python3 run_pipeline.py              # 等价于 python3 -m am_transfer.cli all
  python3 run_pipeline.py pipeline     # 仅跑管线（复用 data/raw）
  python3 run_pipeline.py verify       # 仅验收
  python3 run_pipeline.py demo --selftest
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from am_transfer.cli import main  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:] or ["all"]
    raise SystemExit(main(argv))
