#!/usr/bin/env python3
"""兼容入口：等价于 ``python3 run.py``（工作区根目录下的主入口）。"""

from __future__ import annotations

from run import main


if __name__ == "__main__":
    raise SystemExit(main())
