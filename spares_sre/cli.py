"""Command-line interface using only the Python standard library."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .persistence import PersistenceError, ScenarioStore
from .runner import build_run, run_summary


DEFAULT_DB = "artifacts/spares_sre.db"
DEFAULT_OUT = "artifacts/latest_run.json"


def _write_json(path: str | Path, value: Any) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _add_db_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite snapshot path")


def _cmd_run(args: argparse.Namespace) -> int:
    result = build_run(args.scenario)
    summary = run_summary(result)
    if not args.no_save:
        with ScenarioStore(args.db) as store:
            metadata = store.save_run(
                scenario_id=result["scenario_id"],
                input_fingerprint=result["input_fingerprint"],
                run_id=result["run_id"],
                result=result,
                summary=summary,
            )
        result["persistence"] = metadata
        summary["persistence"] = metadata
    _write_json(args.out, result)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["analysis"]["isolation_nonincrease_ok"] else 2


def _cmd_export(args: argparse.Namespace) -> int:
    try:
        with ScenarioStore(args.db) as store:
            result = store.export_latest(args.scenario)
    except PersistenceError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.out:
        _write_json(args.out, result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    try:
        with ScenarioStore(args.db) as store:
            history = store.history_versions(args.scenario)
    except PersistenceError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(history, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from tools.verify_acceptance import verify

    report = verify(
        scenario_dir=args.scenario,
        db_path=None if args.no_db else args.db,
        main_result_path=args.main_result,
    )
    _write_json(args.out, report)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["summary"]["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spares-sre",
        description="After-sales spare-parts dependency replay and mitigation planner",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="run one scenario and persist a snapshot")
    run_parser.add_argument("--scenario", default="scenario/input", help="input directory")
    run_parser.add_argument("--out", default=DEFAULT_OUT, help="JSON output path")
    run_parser.add_argument("--no-save", action="store_true", help="do not write SQLite")
    _add_db_argument(run_parser)
    run_parser.set_defaults(handler=_cmd_run)

    export_parser = subparsers.add_parser(
        "export", help="export the latest stored result for a scenario"
    )
    export_parser.add_argument("--scenario", required=True)
    export_parser.add_argument("--out", default="", help="optional JSON output path")
    _add_db_argument(export_parser)
    export_parser.set_defaults(handler=_cmd_export)

    history_parser = subparsers.add_parser(
        "history", help="list version metadata for a scenario"
    )
    history_parser.add_argument("--scenario", required=True)
    _add_db_argument(history_parser)
    history_parser.set_defaults(handler=_cmd_history)

    verify_parser = subparsers.add_parser(
        "verify", help="compare the engine with the independent naive replay"
    )
    verify_parser.add_argument("--scenario", default="scenario/input")
    verify_parser.add_argument("--main-result", default=DEFAULT_OUT)
    verify_parser.add_argument("--out", default="artifacts/acceptance_report.json")
    verify_parser.add_argument("--no-db", action="store_true")
    _add_db_argument(verify_parser)
    verify_parser.set_defaults(handler=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.handler(args)
