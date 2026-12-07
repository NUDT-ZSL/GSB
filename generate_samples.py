#!/usr/bin/env python3
"""顶层入口：生成固定种子样本（等价于 python3 -m motion_replay generate）。"""
from __future__ import annotations

import sys

from motion_replay.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
