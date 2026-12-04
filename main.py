#!/usr/bin/env python3
"""仓库根目录便捷入口：`python3 main.py <子命令> [参数]`。

等价于 `python3 -m flowkernel <子命令>`，例如：
    python3 main.py all
    python3 main.py run --query-id Q001 --decisions
"""

from flowkernel.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
