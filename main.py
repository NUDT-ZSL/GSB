#!/usr/bin/env python3
"""项目主入口：等价于 ``python fabric_cli.py``。

常用：
    python main.py all       # 生成样本 + 全链路 + 批次 + 增量 + 验收
    python main.py verify    # 运行验收并按结果返回退出码
    python main.py generate  # 仅生成固定种子样本
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fabric_inspect.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
