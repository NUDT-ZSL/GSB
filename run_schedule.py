#!/usr/bin/env python3
"""轮对入库检修离线调度内核命令行入口。

用法见 `python run_schedule.py --help` 或 README.md。
仅依赖 Python 3.10+ 标准库。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wheel_sched.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
