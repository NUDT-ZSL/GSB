#!/usr/bin/env python3
"""渡轮验票 B+Tree 内核一键入口。

用法：
    python3 run.py                 # 固定种子 20261207 全量运行 + 验收 + 重跑核对
    python3 run.py --seed 42 --quiet
    python3 run.py --leaf-capacity 8 --internal-capacity 5 --fill-factor 0.5

仅依赖 Python 标准库（sqlite3/json/random 等），无需安装第三方包。
"""

from __future__ import annotations

import sys
from pathlib import Path

from ferrybtree.app import run_all


def main() -> int:
    workspace = Path(__file__).resolve().parent
    return run_all(["--workspace", str(workspace)] + sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
