#!/usr/bin/env python3
"""Stream-query an ocean attribution JSONL ledger by document and depth."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", required=True, help="JSONL account file")
    parser.add_argument("--doc", type=int, help="filter by zero-based document index")
    parser.add_argument("--depth", type=int, help="filter by container-stack depth")
    parser.add_argument("--key-contains", help="filter by raw or decoded key text/path")
    parser.add_argument("--limit", type=int, default=0, help="maximum rows to print (0 = all)")
    args = parser.parse_args()

    printed = 0
    with Path(args.accounts).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            row: dict[str, Any] = json.loads(line)
            if args.doc is not None and int(row.get("doc_index", -1)) != args.doc:
                continue
            if args.depth is not None and int(row.get("depth", -1)) != args.depth:
                continue
            if args.key_contains is not None:
                haystack = " ".join(
                    str(row.get(field, ""))
                    for field in ("key_raw", "key_text", "key_path", "key_role")
                )
                if args.key_contains not in haystack:
                    continue
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))
            printed += 1
            if args.limit and printed >= args.limit:
                break

    print(f"# matched={printed} source={args.accounts} lines={line_number}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
