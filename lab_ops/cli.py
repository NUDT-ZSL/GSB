"""Command-line interface for the laboratory materialized-view prototype."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import LabEngine
from .samples import DEFAULT_SEED, generate_sample_directory
from .util import write_json


def _print_payload(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str))


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "run": {
            "run_id": report["run"]["run_id"],
            "state": report["run"]["state"],
            "seed": report["run"]["seed"],
            "latest_logical_ts": report["run"]["latest_logical_ts"],
        },
        "queries": [
            {
                "query_id": query["query_id"],
                "selected_view": query["selected_view"],
                "final_mode": query["final_mode"],
                "reason_code": query["reason_code"],
                "coverage": [
                    {
                        "view": item["view"],
                        "conclusion": item["conclusion"],
                        "reason_codes": item["reason_codes"],
                    }
                    for item in query["coverage"]
                ],
                "comparison_consistent": query["comparison"].get("consistent"),
            }
            for query in report["queries"]
        ],
        "views": {
            name: {
                "refresh_cost_total": value["refresh_cost_total"],
                "refresh_count": value["refresh_count"],
                "stale_groups": value["stale_groups"],
                "freshness_overdue_groups": value["freshness_overdue_groups"],
                "verification": value["verification"],
            }
            for name, value in report["views"].items()
        },
        "dedupe": {
            "count": report["dedupe"]["count"],
            "deduped_session_keys": report["dedupe"]["deduped_session_keys"],
        },
        "boundary_check": report["boundary_check"],
        "checks": report["checks"],
    }


def _add_common_sample_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--sample-dir",
        default="samples",
        help="sample directory (default: ./samples)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate deterministic lab-session samples and verify materialized-view "
            "coverage, refresh routing, incremental refresh, and fallback equivalence."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="regenerate sample files")
    _add_common_sample_args(generate)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--reset",
        action="store_true",
        help="delete and recreate the sample directory",
    )

    run = subparsers.add_parser("run", help="run ingestion, routing, refresh, and checks")
    _add_common_sample_args(run)
    run.add_argument(
        "--db",
        default="runtime/lab_ops.sqlite3",
        help="SQLite database path (default: runtime/lab_ops.sqlite3)",
    )
    run.add_argument(
        "--report",
        default="runtime/lab_ops_report.json",
        help="JSON report path (default: runtime/lab_ops_report.json)",
    )
    run.add_argument(
        "--reset",
        action="store_true",
        help="discard the database and rebuild from the sample",
    )
    run.add_argument(
        "--stop-after-batch",
        default=None,
        help=(
            "pause after queries for this batch and before its automatic refresh; "
            "rerun the same command without this flag to resume"
        ),
    )
    run.add_argument(
        "--summary",
        action="store_true",
        help="print a compact result summary instead of the full report",
    )

    boundary = subparsers.add_parser(
        "check-boundaries", help="run the manually annotated boundary cases"
    )
    _add_common_sample_args(boundary)
    boundary.add_argument(
        "--db",
        default="runtime/lab_ops.sqlite3",
        help="SQLite database path (default: runtime/lab_ops.sqlite3)",
    )
    boundary.add_argument("--reset", action="store_true")

    demo = subparsers.add_parser(
        "demo", help="generate the default sample and run the full demonstration"
    )
    demo.add_argument("--sample-dir", default="samples")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--db", default="runtime/lab_ops.sqlite3")
    demo.add_argument("--report", default="runtime/lab_ops_report.json")
    demo.add_argument("--reset", action="store_true")
    demo.add_argument("--summary", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        manifest = generate_sample_directory(
            args.sample_dir,
            seed=args.seed,
            reset=args.reset,
        )
        _print_payload({"sample_dir": str(Path(args.sample_dir)), **manifest})
        return 0

    if args.command == "check-boundaries":
        with LabEngine(
            args.sample_dir,
            args.db,
            reset=args.reset,
        ) as engine:
            result = engine.check_boundaries_only()
        _print_payload(result)
        return 0 if result["boundary_check"]["passed"] else 2

    if args.command == "demo":
        generate_sample_directory(args.sample_dir, seed=args.seed, reset=args.reset)
    with LabEngine(
        args.sample_dir,
        args.db,
        reset=args.reset,
        stop_after_batch=getattr(args, "stop_after_batch", None),
    ) as engine:
        report = engine.run()
    if args.report != "-":
        write_json(args.report, report)
    payload = _summary(report) if args.summary else report
    _print_payload(payload)
    if report["run"]["state"] == "PAUSED":
        return 0
    return 0 if all(report["checks"].values()) else 2


if __name__ == "__main__":
    sys.exit(main())
