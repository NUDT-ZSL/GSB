"""命令行入口：python -m plankton_health。"""

from __future__ import annotations

import json
import os
import sys

from .pipeline import run


def main() -> int:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    report = run(base_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["overall_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
