"""Command line interface for generation, execution and history queries."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .generator import DEFAULT_SEED, generate_to_directory
from .kernel import query_history, run_kernel
from .reclamation import reclaim_batch
from .storage import connect
from .util import write_json
from .verification import verify


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _add_common_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir",
        "--input-dir",
        dest="data_dir",
        default="data",
        help="directory containing generator output (default: data)",
    )
    parser.add_argument(
        "--out",
        "--output-dir",
        dest="out_dir",
        default="output",
        help="artifact output directory (default: output)",
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite ledger path (default: OUT/ledger.sqlite)",
    )
    parser.add_argument(
        "--retention",
        dest="retention",
        type=int,
        default=None,
        help="tombstone retention period in logical ticks",
    )
    parser.add_argument(
        "--batch-size",
        "--batch-limit",
        dest="batch_size",
        type=int,
        default=None,
        help="maximum physical reclamations per batch",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="continue an interrupted persisted run with identical inputs",
    )
    parser.add_argument(
        "--max-logical-time",
        type=int,
        default=None,
        help="optional upper bound for automatic reclamation",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m legal_deletion",
        description="Legal version deletion protection and tombstone reclamation kernel",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="write deterministic sample and embedded truth"
    )
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument(
        "--out",
        "--data-dir",
        dest="out_dir",
        default="data",
        help="sample output directory (default: data)",
    )

    run_parser = subparsers.add_parser(
        "run", help="build chains, adjudicate, tombstone, reclaim and verify"
    )
    _add_common_run_args(run_parser)

    all_parser = subparsers.add_parser(
        "all", help="generate DEFAULT_SEED sample and run the full kernel"
    )
    all_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    _add_common_run_args(all_parser)

    reclaim_parser = subparsers.add_parser(
        "reclaim", help="execute one persisted reclamation batch"
    )
    reclaim_parser.add_argument("--db", required=True, dest="db_path")
    reclaim_parser.add_argument("--logical-time", required=True, type=int)
    reclaim_parser.add_argument(
        "--batch-size", "--batch-limit", dest="batch_size", type=int, default=2
    )

    query_parser = subparsers.add_parser(
        "query", help="query history by request, logical time or object"
    )
    query_parser.add_argument("--db", required=True, dest="db_path")
    query_parser.add_argument(
        "--request",
        "--request-id",
        dest="request_id",
        default=None,
    )
    query_parser.add_argument("--logical-time", type=int, default=None)
    query_parser.add_argument("--object", "--object-id", dest="object_id", default=None)

    verify_parser = subparsers.add_parser(
        "verify", help="run graph traversal verification against current ledger"
    )
    verify_parser.add_argument("--db", required=True, dest="db_path")
    verify_parser.add_argument("--logical-time", type=int, required=True)
    verify_parser.add_argument("--baseline-snapshot", type=int, default=None)
    verify_parser.add_argument("--report-path", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "generate":
        summary = generate_to_directory(args.out_dir, args.seed)
        _print(summary)
        return 0

    if args.command in {"run", "all"}:
        if args.command == "all":
            generated = generate_to_directory(args.data_dir, args.seed)
            _print(
                {
                    "generated": generated,
                    "next": f"run with --data-dir {args.data_dir} --out {args.out_dir}",
                }
            )
        summary = run_kernel(
            args.data_dir,
            args.out_dir,
            db_path=args.db_path,
            retention=args.retention,
            batch_size=args.batch_size,
            resume=args.resume,
            max_logical_time=args.max_logical_time,
        )
        _print(summary)
        return 0 if summary["adjudication_comparison_consistent"] and (
            summary["verification"]["consistent"]
        ) else 2

    if args.command == "reclaim":
        connection = connect(args.db_path)
        try:
            result = reclaim_batch(
                connection,
                logical_time=args.logical_time,
                batch_limit=args.batch_size,
            )
        finally:
            connection.close()
        _print(result)
        return 0

    if args.command == "query":
        connection = connect(args.db_path)
        try:
            result = query_history(
                connection,
                request_id=args.request_id,
                logical_time=args.logical_time,
                object_id=args.object_id,
            )
        finally:
            connection.close()
        _print(result)
        return 0

    if args.command == "verify":
        connection = connect(args.db_path)
        try:
            report = verify(
                connection,
                logical_time=args.logical_time,
                baseline_snapshot_no=args.baseline_snapshot,
            )
        finally:
            connection.close()
        if args.report_path:
            write_json(Path(args.report_path), report)
        _print(report)
        return 0 if report["consistent"] else 2

    return 1


if __name__ == "__main__":
    sys.exit(main())

