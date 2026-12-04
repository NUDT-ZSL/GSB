#!/usr/bin/env python3
"""把 JSON 清单导入正在运行的资源版本服务。

示例::

    python3 scripts/generate_manifest.py
    python3 app.py &
    python3 scripts/import_manifest.py data/manifest.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rvs.paths import resolve_port  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="导入水轮机监测配置清单到资源版本服务")
    parser.add_argument("manifest", nargs="?", default=str(PROJECT_ROOT / "data" / "manifest.json"))
    parser.add_argument("--base-url", default=None, help="服务地址（默认 http://127.0.0.1:RVS_PORT 或 8765）")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    if not manifest_path.is_file():
        print(f"[import] 清单文件不存在: {manifest_path}（可先运行 scripts/generate_manifest.py）", file=sys.stderr)
        return 2
    document = json.loads(manifest_path.read_text(encoding="utf-8"))

    base_url = args.base_url or f"http://127.0.0.1:{resolve_port(args.port)}"
    try:
        response = requests.post(f"{base_url}/api/import", json=document, timeout=15)
    except requests.RequestException as exc:
        print(f"[import] 无法连接服务 {base_url}: {exc}", file=sys.stderr)
        return 2

    print(f"[import] POST {base_url}/api/import -> HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError:
        print(response.text)
        return 1
    print(json.dumps(body, ensure_ascii=False, indent=2))
    if response.status_code not in (200, 201):
        return 1
    print(f"[import] 成功建立 {body.get('importedCount')} 个对象的版本基线")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
