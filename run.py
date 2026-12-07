#!/usr/bin/env python3
"""换热站分片回收裁决平台 — 命令行入口。

示例：
  python3 run.py generate                       # 生成 data/ 样本
  python3 run.py run --input data/sample --output output/sample
  python3 run.py verify                        # 验收自检
  python3 run.py demo                          # 一键全流程
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from heat_reclaim.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
