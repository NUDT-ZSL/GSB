#!/usr/bin/env python3
"""碳通量同步故障转移推演系统命令行入口。

用法示例：
    python run.py generate
    python run.py validate --input inputs/main
    python run.py run --input inputs/main
    python run.py run-all
    python run.py verify
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from carbon_sync.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
