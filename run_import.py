#!/usr/bin/env python3
"""主处理程序入口：解析声明 -> 生成事件 -> 事务导入 -> 延迟校验 -> 裁决 -> 快照/日记。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parts_import.cli import run_command  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(run_command(sys.argv[1:]))
