"""支持 ``python3 -m motion_replay`` 命令入口。"""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
