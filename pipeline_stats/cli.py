from __future__ import annotations

import argparse
import sqlite3
import sys
import traceback
from pathlib import Path
from typing import Any, Sequence

from .config import ConfigError, load_changes, load_config
from .kernel import RunOptions, run_kernel
from .ledger import (
    connect_database,
    initialize_store,
    query_ledger,
    query_summary_versions,
)
from .prepare import PrepareError, prepare_database
from .util import dumps_json


class CLIError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_error(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message}
        error.update(self.detail)
        return error


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CLIError("E_ARGUMENT", message)


def _emit(payload: dict[str, Any], output: str | None, *, pretty: bool) -> None:
    text = dumps_json(payload, pretty=pretty)
    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
    sys.stdout.write(text + "\n")


def _base_error(
    code: str,
    message: str,
    exit_code: int,
    **detail: Any,
) -> dict[str, Any]:
    error = {"code": code, "message": message}
    error.update(detail)
    return {
        "status": "error",
        "exit_code": exit_code,
        "business_codes": [code],
        "errors": [error],
    }


def _validate_threshold(value: float, name: str) -> float:
    if not 0 <= value <= 1:
        raise CLIError("E_ARGUMENT", f"{name} must be between 0 and 1", field=name)
    return value


def _build_parser() -> JSONArgumentParser:
    parser = JSONArgumentParser(
        prog="pipeline_stats",
        description="SQLite pipeline statistics collection and plan-refresh kernel",
    )
    parser.add_argument("--version", action="version", version="pipeline_stats 1.0")
    subparsers = parser.add_subparsers(dest="command")

    prepare = subparsers.add_parser(
        "prepare",
        help="create deterministic pipeline tables, sample data, baseline summaries and change counts",
    )
    prepare.add_argument("--db", default="pipeline.db", help="SQLite database path")
    prepare.add_argument("--config", default="pipeline_config.json", help="table/query definition JSON")
    prepare.add_argument("--changes", default="change_counts.json", help="output change-count JSON")
    prepare.add_argument("--seed", type=int, default=None, help="override the fixed sample seed")
    prepare.add_argument("--force", action="store_true", help="replace an existing database")
    prepare.add_argument("--output", default=None, help="also write the JSON report to this path")
    prepare.add_argument("--compact", action="store_true", help="emit compact JSON")

    run = subparsers.add_parser(
        "run",
        help="collect trigger-eligible summaries, decide refresh, and compare query plans",
    )
    run.add_argument("--db", default="pipeline.db", help="SQLite database path")
    run.add_argument("--config", default="pipeline_config.json", help="table/query definition JSON")
    run.add_argument("--changes", default="change_counts.json", help="change-count JSON")
    run.add_argument("--output", default=None, help="also write the JSON report to this path")
    run.add_argument("--sample-budget", type=int, default=None, help="per-table sample row budget override")
    run.add_argument("--buckets", type=int, default=None, help="histogram bucket-count override")
    run.add_argument("--change-threshold", type=float, default=None, help="relative change-rate threshold")
    run.add_argument("--stale-threshold", type=float, default=None, help="summary stale-degree threshold")
    run.add_argument(
        "--low-cardinality-threshold",
        type=int,
        default=None,
        help="sampled distinct-value threshold reported as exact",
    )
    run.add_argument("--seed", type=int, default=None, help="override the deterministic sampling seed")
    run.add_argument("--compact", action="store_true", help="emit compact JSON")

    ledger = subparsers.add_parser(
        "ledger",
        help="trace summary versions and refresh decisions by table and version",
    )
    ledger.add_argument("--db", default="pipeline.db", help="SQLite database path")
    ledger.add_argument("--table", default=None, help="filter by table")
    ledger.add_argument("--version", type=int, default=None, help="filter by version")
    ledger.add_argument("--include-payload", action="store_true", help="include histogram and NDV payloads")
    ledger.add_argument("--limit", type=int, default=1000, help="maximum ledger rows")
    ledger.add_argument("--output", default=None, help="also write the JSON report to this path")
    ledger.add_argument("--compact", action="store_true", help="emit compact JSON")
    return parser


def _run_prepare(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.seed is not None and args.seed < 0:
        raise CLIError("E_ARGUMENT", "--seed must not be negative")
    report = prepare_database(
        database=args.db,
        config_path=args.config,
        changes_path=args.changes,
        seed=args.seed,
        force=args.force,
    )
    return report, int(report["exit_code"])


def _run_pipeline(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.sample_budget is not None and args.sample_budget < 0:
        raise CLIError("E_ARGUMENT", "--sample-budget must not be negative")
    if args.buckets is not None and args.buckets <= 0:
        raise CLIError("E_ARGUMENT", "--buckets must be positive")
    if args.low_cardinality_threshold is not None and args.low_cardinality_threshold < 0:
        raise CLIError("E_ARGUMENT", "--low-cardinality-threshold must not be negative")
    if args.seed is not None and args.seed < 0:
        raise CLIError("E_ARGUMENT", "--seed must not be negative")
    if args.change_threshold is not None:
        _validate_threshold(args.change_threshold, "--change-threshold")
    if args.stale_threshold is not None:
        _validate_threshold(args.stale_threshold, "--stale-threshold")

    config = load_config(args.config)
    changes = load_changes(args.changes)
    if not Path(args.db).exists():
        raise CLIError(
            "E_DATABASE_NOT_FOUND",
            f"database not found: {args.db}",
            path=args.db,
        )
    report = run_kernel(
        database=args.db,
        config=config,
        changes=changes,
        options=RunOptions(
            sample_budget=args.sample_budget,
            bucket_count=args.buckets,
            change_rate_threshold=args.change_threshold,
            stale_threshold=args.stale_threshold,
            low_cardinality_threshold=args.low_cardinality_threshold,
            sample_seed=args.seed,
        ),
    )
    return report, int(report["exit_code"])


def _run_ledger(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if not Path(args.db).exists():
        raise CLIError(
            "E_DATABASE_NOT_FOUND",
            f"database not found: {args.db}",
            path=args.db,
        )
    connection = connect_database(args.db, create=False)
    try:
        initialize_store(connection)
        ledger_rows = query_ledger(
            connection,
            table_name=args.table,
            version=args.version,
            limit=args.limit,
        )
        summaries = query_summary_versions(
            connection,
            table_name=args.table,
            version=args.version,
            include_payload=args.include_payload,
        )
    finally:
        connection.close()
    return (
        {
            "status": "ok",
            "exit_code": 0,
            "business_codes": [],
            "database": args.db,
            "filters": {
                "table": args.table,
                "version": args.version,
            },
            "summary_versions": summaries,
            "ledger": ledger_rows,
        },
        0,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    pretty = "--compact" not in arguments
    output = None
    if "--output" in arguments:
        output_index = arguments.index("--output")
        if output_index + 1 < len(arguments):
            output = arguments[output_index + 1]

    try:
        args = parser.parse_args(arguments)
        if args.command is None:
            raise CLIError("E_ARGUMENT", "a subcommand is required: prepare, run, or ledger")
        if args.command == "prepare":
            report, exit_code = _run_prepare(args)
        elif args.command == "run":
            report, exit_code = _run_pipeline(args)
        elif args.command == "ledger":
            report, exit_code = _run_ledger(args)
        else:
            raise CLIError("E_ARGUMENT", f"unknown subcommand: {args.command}")
        _emit(report, output or getattr(args, "output", None), pretty=pretty)
        return exit_code
    except ConfigError as exc:
        payload = _base_error(exc.code, exc.message, 2, **exc.detail)
        _emit(payload, output, pretty=pretty)
        return 2
    except PrepareError as exc:
        payload = _base_error(exc.code, exc.message, 2, **exc.detail)
        _emit(payload, output, pretty=pretty)
        return 2
    except CLIError as exc:
        payload = _base_error(exc.code, exc.message, 2, **exc.detail)
        _emit(payload, output, pretty=pretty)
        return 2
    except FileNotFoundError as exc:
        payload = _base_error(
            "E_DATABASE_NOT_FOUND",
            f"database not found: {exc}",
            2,
            path=str(exc),
        )
        _emit(payload, output, pretty=pretty)
        return 2
    except sqlite3.Error as exc:
        payload = _base_error(
            "E_SQLITE",
            f"SQLite error: {exc}",
            5,
            sqlite_error=str(exc),
        )
        _emit(payload, output, pretty=pretty)
        return 5
    except Exception as exc:  # pragma: no cover - defensive JSON envelope
        payload = _base_error(
            "E_INTERNAL",
            f"internal error: {exc}",
            5,
            traceback=traceback.format_exc(limit=8),
        )
        _emit(payload, output, pretty=pretty)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())

