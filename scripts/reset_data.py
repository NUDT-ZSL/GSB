#!/usr/bin/env python3
"""清空运行时存储文件（保留 manifest.json），便于反复回放。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs import STORE_FILENAME  # noqa: E402
from rvs.paths import resolve_data_dir  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="删除 data/store.json 与临时文件")
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args()
    data_dir = resolve_data_dir(args.data_dir)
    removed = []
    for name in (STORE_FILENAME, "store.lock"):
        target = data_dir / name
        if target.exists():
            target.unlink()
            removed.append(str(target))
    for tmp in data_dir.glob(".store-*.tmp"):
        tmp.unlink()
        removed.append(str(tmp))
    if removed:
        for path in removed:
            print(f"[reset] 已删除 {path}")
    else:
        print(f"[reset] {data_dir} 下没有运行时存储文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
