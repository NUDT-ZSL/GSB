"""支持 ``python3 -m gsb_recon <command>`` 入口。"""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
