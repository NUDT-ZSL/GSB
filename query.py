#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys

from wind_archive.diagnostics import build_diagnostic
from wind_archive.errors import ArchiveError
from wind_archive.io_utils import canonical_json, read_json, write_json
from wind_archive.query_engine import run_query


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a deterministic cross-shard wind-load archive query."
    )
    parser.add_argument("--image", required=True)
    parser.add_argument("--query", required=True)
    parser.add_argument("--output", default=None, help="defaults to stdout")
    parser.add_argument(
        "--unavailable-shard",
        action="append",
        default=[],
        help="override/add a timeout shard id; may be repeated",
    )
    parser.add_argument("--unavailable-status", default="timeout")
    parser.add_argument("--unavailable-reason", default="operator marked shard timeout")
    parser.add_argument("--diagnose-blade", type=int)
    parser.add_argument("--diagnose-point")
    parser.add_argument("--indent", type=int, default=2)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if (args.diagnose_blade is None) != (args.diagnose_point is None):
        parser.error("--diagnose-blade and --diagnose-point must be used together")
    try:
        image = read_json(args.image)
        query = read_json(args.query)
        overrides = [
            {
                "shard_id": shard_id,
                "status": args.unavailable_status,
                "reason": args.unavailable_reason,
            }
            for shard_id in args.unavailable_shard
        ]
        result = run_query(image, query, unavailable_overrides=overrides)
        if args.diagnose_blade is not None:
            result["diagnostic"] = build_diagnostic(
                image,
                query,
                args.diagnose_blade,
                args.diagnose_point,
                unavailable_overrides=overrides,
            )
        if args.output:
            write_json(args.output, result, indent=args.indent)
        else:
            sys.stdout.write(canonical_json(result, indent=args.indent))
    except ArchiveError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

