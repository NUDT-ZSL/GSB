#!/usr/bin/env python3
"""顶层入口：按记录号/版本回读 SQLite（等价于 python3 -m motion_replay query）。"""
from __future__ import annotations

import sys

from motion_replay.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["query", *sys.argv[1:]]))
