#!/usr/bin/env python3
"""主程序入口：一键运行确定性生成、重建内核、增量比对、SQLite 账目与验收。

用法：
    python3 run.py            # 等价于 python3 -m gsb_recon all
    python3 run.py verify     # 仅重新执行验收核对
    python3 run.py generate   # 仅重新生成固定种子样本
"""
from __future__ import annotations

import sys

from gsb_recon.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["all"]))
