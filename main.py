#!/usr/bin/env python3
"""GSB 机场地面保障调度裁决内核 —— 命令行入口。

示例：
    python3 main.py generate --out data/sample --seed 20261206
    python3 main.py run --input data/sample --output output/sample

仅使用 Python 3 标准库。
"""

from gsb_kernel.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
