#!/usr/bin/env python3
"""Look up a candidate or category in the SQLite suppression ledgers."""

from __future__ import annotations

import argparse
import sys

from plankton_nms.cli_utils import DEFAULT_DB_PATH, emit_error, emit_json
from plankton_nms.persistence import (
    list_runs,
    query_candidate,
    query_category,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="SQLite ledger path.")
    parser.add_argument("--run-id", default=None, help="Run id; defaults to latest.")
    parser.add_argument("--candidate-id", type=int, default=None)
    parser.add_argument("--category", type=int, default=None)
    parser.add_argument(
        "--list-runs",
        action="store_true",
        help="List runs instead of querying a candidate/category.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.list_runs:
            emit_json({"code": "OK", "runs": list_runs(args.db)})
            return 0
        if args.candidate_id is None and args.category is None:
            return emit_error(
                "E_ARGS",
                "Provide --candidate-id, --category, or --list-runs.",
            )
        payload: dict = {"code": "OK", "db_path": args.db}
        if args.candidate_id is not None:
            payload["candidate_lookup"] = query_candidate(
                args.db,
                args.candidate_id,
                run_id=args.run_id,
            )
        if args.category is not None:
            payload["category_lookup"] = query_category(
                args.db,
                args.category,
                run_id=args.run_id,
            )
        emit_json(payload)
        return 0
    except (FileNotFoundError, LookupError) as error:
        return emit_error("E_NOT_FOUND", str(error))


if __name__ == "__main__":
    sys.exit(main())
