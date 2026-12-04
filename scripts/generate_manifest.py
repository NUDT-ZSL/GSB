#!/usr/bin/env python3
"""按固定目录生成 ``data/manifest.json`` 导入清单（确定性内容）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs import MANIFEST_FILENAME
from rvs.catalog import MANIFEST_DOCUMENT
from rvs.paths import resolve_data_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="生成水轮机监测配置导入清单")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认项目 data/）")
    args = parser.parse_args()

    data_dir = resolve_data_dir(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    target = data_dir / MANIFEST_FILENAME
    target.write_text(json.dumps(MANIFEST_DOCUMENT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[manifest] 已写出 {target}（{len(MANIFEST_DOCUMENT['objects'])} 个对象，seed={MANIFEST_DOCUMENT['seed']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
