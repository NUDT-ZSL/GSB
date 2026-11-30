"""Command-line interface for the local audit kernel."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from typing import Any

from . import __version__
from .engine import append_events, recover, verify
from .errors import AuditError, IntegrityError


def _emit_json(value: Any) -> None:
    sys.stdout.write(
        json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
        )
        + "\n"
    )


def _add_common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", required=True, help="SQLite checkpoint database path")
    parser.add_argument("--log", required=True, help="append-only JSONL audit log path")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit.py",
        description="Local deterministic chain-audit kernel for document events.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    append_parser = subparsers.add_parser(
        "append", help="validate, sort, chain, and append an event sequence"
    )
    append_parser.add_argument("--input", required=True, help="event sequence JSON file")
    _add_common_paths(append_parser)
    append_parser.add_argument("--batch-size", type=int, help="records per checkpoint batch")
    append_parser.add_argument(
        "--checkpoint-interval",
        type=int,
        help="alias of --batch-size; if both are supplied they must match",
    )
    append_parser.add_argument(
        "--reset",
        action="store_true",
        help="remove an existing log/database before appending",
    )
    append_parser.add_argument(
        "--report",
        help="optional path for a deterministic append summary JSON file",
    )

    verify_parser = subparsers.add_parser(
        "verify", help="replay the log and compare every record and checkpoint"
    )
    _add_common_paths(verify_parser)
    verify_parser.add_argument("--report", required=True, help="audit evidence report path")

    recover_parser = subparsers.add_parser(
        "recover", help="repair hashes/checkpoints from the latest trusted checkpoint"
    )
    _add_common_paths(recover_parser)
    recover_parser.add_argument("--report", required=True, help="recovery report path")

    return parser


def _append_command(args: argparse.Namespace) -> int:
    result = append_events(
        args.db,
        args.log,
        args.input,
        cli_batch_size=args.batch_size,
        cli_checkpoint_interval=args.checkpoint_interval,
        reset=args.reset,
        report_path=args.report,
    )
    _emit_json(result)
    return 0


def _verify_command(args: argparse.Namespace) -> int:
    report = verify(args.db, args.log, args.report)
    _emit_json(report)
    if not report["verification"]["passed"]:
        raise IntegrityError(
            f"audit verification failed: {report['final_conclusion_label']} "
            f"({report['final_conclusion']})"
        )
    return 0


def _recover_command(args: argparse.Namespace) -> int:
    report = recover(args.db, args.log, args.report)
    _emit_json(report)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "append":
            return _append_command(args)
        if args.command == "verify":
            return _verify_command(args)
        if args.command == "recover":
            return _recover_command(args)
        raise AuditError("E_AUDIT_INTERNAL", f"unsupported command: {args.command}")
    except AuditError as exc:
        sys.stderr.write(f"{exc.code}: {exc.message}\n")
        return exc.exit_code
    except sqlite3.Error as exc:
        sys.stderr.write(f"E_AUDIT_SQLITE: unexpected SQLite failure: {exc}\n")
        return 2
    except OSError as exc:
        sys.stderr.write(f"E_AUDIT_IO: unexpected I/O failure: {exc}\n")
        return 2
    except KeyboardInterrupt:
        sys.stderr.write("E_AUDIT_INTERRUPTED: operation interrupted\n")
        return 130
    except Exception as exc:  # pragma: no cover - final safety net
        sys.stderr.write(f"E_AUDIT_INTERNAL: unexpected failure: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
