#!/usr/bin/env python3
"""验收入口：独立完整性复算、场景核对与确定性比对。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from parts_import.cli import verify_command  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(verify_command(sys.argv[1:]))
