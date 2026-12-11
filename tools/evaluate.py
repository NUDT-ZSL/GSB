#!/usr/bin/env python3
"""RootBatch 评测入口：等价于 ``python -m rootbatch.acceptance``。

用法::

    python tools/evaluate.py [--data-root data] [--out artifacts/rootbatch-acceptance]

退出码 0 表示全部质量、归属、不变性与资源闸门通过。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rootbatch.acceptance import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
