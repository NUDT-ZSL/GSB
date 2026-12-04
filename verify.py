#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys

from wind_archive.errors import ArchiveError
from wind_archive.io_utils import canonical_json, read_json, write_json
from wind_archive.verification import verify_query


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify merge ordering, adjudication and shard accounting."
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
    parser.add_argument("--indent", type=int, default=2)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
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
        report = verify_query(
            image, query, unavailable_overrides=overrides
        )
        if args.output:
            write_json(args.output, report, indent=args.indent)
        else:
            sys.stdout.write(canonical_json(report, indent=args.indent))
    except ArchiveError as exc:
        parser.error(str(exc))
    if not report["passed"]:
        print(
            "verification failed: "
            + ", ".join(report["summary"]["failed_checks"]),
            file=sys.stderr,
        )
        return 1
    print("verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

