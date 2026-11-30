"""Command line interface for deterministic cold-chain savepoint runs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .case import load_case
from .engine import TransactionManager
from .errors import TxManagerError
from .report import build_report, load_json, write_json
from .verify import replay_record, verify_case


def _print_summary(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _cmd_run(args: argparse.Namespace) -> int:
    case = load_case(args.case)
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    record_path = outdir / "run_record.json"
    report_path = outdir / "run_report.json"
    verification_path = outdir / "verification.json"
    database_path = outdir / "transaction.db"

    manager = TransactionManager(case, database_path)
    record = manager.run()
    write_json(record_path, record)

    verification = None
    exit_code = 0
    if not args.no_verify:
        verification = verify_case(
            case,
            record,
            workdir=outdir / "verify",
        )
        write_json(verification_path, verification)
        if verification["status"] != "PASS":
            exit_code = 1
    report = build_report(record, verification=verification)
    write_json(report_path, report)
    _print_summary(
        {
            "status": (
                "PASS"
                if verification is None or verification["status"] == "PASS"
                else "FAIL"
            ),
            "decision": record["outcome"]["decision"],
            "reason": record["outcome"]["reason"],
            "case_id": case.case_id,
            "record": str(record_path),
            "report": str(report_path),
            "verification": str(verification_path) if verification else None,
        }
    )
    return exit_code


def _cmd_replay(args: argparse.Namespace) -> int:
    record = load_json(args.record)
    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    materialize = (
        Path(args.materialize_db).resolve()
        if args.materialize_db
        else outdir / "replayed.db"
    )
    report = replay_record(
        record, workdir=outdir, materialize_db=materialize
    )
    report_path = outdir / "replay_report.json"
    write_json(report_path, report)
    _print_summary(
        {
            "status": report["status"],
            "decision": report["outcome"]["decision"],
            "record": str(Path(args.record).resolve()),
            "report": str(report_path),
            "replayed_database": str(materialize),
        }
    )
    return 0 if report["status"] == "PASS" else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    record = load_json(args.record)
    report = build_report(record)
    _print_summary(
        {
            "case_id": report["case"]["case_id"],
            "decision": report["outcome"]["decision"],
            "savepoints": [
                {
                    "name": item["name"],
                    "instance_id": item["instance_id"],
                    "status": item["status"],
                }
                for item in report["savepoint_summaries"]
            ],
            "data_change_entries": len(report["data_snapshot_diff"]),
            "failures": len(report["failure_recovery"]),
            "lock_events": len(report["locks"]["events"]),
            "cursor_events": len(report["cursors"]["events"]),
        }
    )
    if args.output:
        write_json(args.output, report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m txmanager",
        description=(
            "Nested-savepoint transaction manager for local SQLite cold-chain "
            "handover cases."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run a case and verify it")
    run_parser.add_argument("--case", required=True, help="JSON transaction case")
    run_parser.add_argument(
        "--outdir",
        default="artifacts/run",
        help="directory for database, record, report and verification",
    )
    run_parser.add_argument(
        "--no-verify",
        action="store_true",
        help="skip reference/replay verification",
    )
    run_parser.set_defaults(handler=_cmd_run)

    replay_parser = sub.add_parser(
        "replay", help="replay a persisted record and materialize its final DB"
    )
    replay_parser.add_argument("--record", required=True)
    replay_parser.add_argument("--outdir", default="artifacts/replay")
    replay_parser.add_argument("--materialize-db")
    replay_parser.set_defaults(handler=_cmd_replay)

    inspect_parser = sub.add_parser("inspect", help="summarize a persisted record")
    inspect_parser.add_argument("--record", required=True)
    inspect_parser.add_argument("--output")
    inspect_parser.set_defaults(handler=_cmd_inspect)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except TxManagerError as exc:
        print(
            json.dumps(
                {"status": "ERROR", "error": exc.to_dict()},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2
    except FileNotFoundError as exc:
        print(
            json.dumps(
                {"status": "ERROR", "code": "FILE_NOT_FOUND", "message": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
