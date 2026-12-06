#!/usr/bin/env python3
"""按版本号回看历史版本下的适配关系（或任意表）状态。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parts_import.cli import view_command  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(view_command(sys.argv[1:]))
