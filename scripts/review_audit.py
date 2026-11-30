#!/usr/bin/env python3
"""Offline audit review without going through the HTTP endpoint."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway.core import AdjudicationCore


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Re-run canonicalization and HMAC verification from ledger data."
    )
    parser.add_argument("--config", default="config/gateway.json")
    parser.add_argument("--db", default="data/gateway.sqlite3")
    parser.add_argument("--audit-id")
    parser.add_argument(
        "--verify-all",
        action="store_true",
        help="verify the complete audit hash chain and all record signatures",
    )
    args = parser.parse_args()
    if not args.audit_id and not args.verify_all:
        parser.error("provide --audit-id or --verify-all")

    core = AdjudicationCore(args.config, args.db)
    if args.verify_all:
        result = core.verify_ledger()
    else:
        result = core.review_audit(args.audit_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("consistent") is False or result.get("status") == "NOT_FOUND":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
