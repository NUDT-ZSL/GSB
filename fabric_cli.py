#!/usr/bin/env python3
"""织物条纹检测处理台命令行入口（项目根目录脚本）。

用法示例：
    python fabric_cli.py all
    python fabric_cli.py generate
    python fabric_cli.py run --bandwidth 3.0 --harmonics 1,2
    python fabric_cli.py batch
    python fabric_cli.py incremental
    python fabric_cli.py verify
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fabric_inspect.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
