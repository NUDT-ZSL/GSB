#!/usr/bin/env python3
"""入口脚本：按固定整数种子生成事件流（可独立运行）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parts_import.cli import generate_events_command  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(generate_events_command(sys.argv[1:]))
