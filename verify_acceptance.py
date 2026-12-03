#!/usr/bin/env python3
"""根目录验收入口：运行 57 项验收核对并输出 artifacts/acceptance_report.*。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from am_transfer.acceptance import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
