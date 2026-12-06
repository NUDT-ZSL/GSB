#!/usr/bin/env python3
"""Read a stored query audit report by query id."""

from __future__ import annotations

import argparse
import json

from drainage_pruning.audit import load_query_report, list_query_runs


def main() -> int:
    parser = argparse.ArgumentParser(description="按查询标识回看裁剪与命中明细")
    parser.add_argument("--audit-db", required=True, help="审计账目 SQLite 路径")
    parser.add_argument("--query-id", help="要回看的查询标识")
    parser.add_argument("--list", action="store_true", help="列出最近查询")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    if args.list:
        print(
            json.dumps(
                list_query_runs(args.audit_db, limit=args.limit),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not args.query_id:
        parser.error("必须提供 --query-id 或 --list")
    print(
        json.dumps(
            load_query_report(args.audit_db, args.query_id),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

