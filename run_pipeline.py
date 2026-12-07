#!/usr/bin/env python3
"""顶层入口：运行完整流水线（等价于 python3 -m motion_replay run）。"""
from __future__ import annotations

import sys

from motion_replay.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["run", *sys.argv[1:]]))
