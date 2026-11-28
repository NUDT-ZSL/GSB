#!/usr/bin/env python3
"""发型造型离线推演内核的本地命令行入口。

直接在当前目录运行::

    python3 main.py

即可在 ``outputs/`` 下生成全部固定命名的核验文件。
"""

from hairkernel.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
