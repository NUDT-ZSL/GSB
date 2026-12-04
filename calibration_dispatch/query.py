#!/usr/bin/env python3
"""查询接口便捷入口，等价于 ``python3 query_interface.py query ...``。

示例：
    python3 query.py --instrument INS-01 --round 2
    python3 query.py -i INS-03 -r 6 --workdir /path/to/workdir
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from query_interface import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
