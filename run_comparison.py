#!/usr/bin/env python3
"""Run both operators, generate a per-candidate report, and check reruns."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from plankton_nms.analysis import (
    build_comparison_report,
    compare_reports,
    compute_count_deviations,
)
from plankton_nms.cli_utils import (
    DEFAULT_DB_PATH,
    add_batch_arguments,
    add_config_arguments,
    default_csv_path,
    default_report_path,
    emit_config_error,
    emit_json,
    load_input_or_exit,
)
from plankton_nms.config import ConfigError
from plankton_nms.operators import serial_nms, vectorized_nms
from plankton_nms.persistence import write_run_to_sqlite
from plankton_nms.reporting import (
    read_json,
    write_comparison_csv,
    write_json_atomic,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_config_arguments(parser)
    add_batch_arguments(parser)
    parser.add_argument(
        "--report",
        default=None,
        help="JSON report destination. Defaults to a seed/config-specific path.",
    )
    parser.add_argument("--csv", default=None, help="Per-candidate comparison CSV.")
    parser.add_argument(
        "--previous-report",
        default=None,
        help="Compare this report with the new run. Defaults to --report if it exists.",
    )
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="SQLite ledger path.")
    parser.add_argument("--no-db", action="store_true", help="Do not write SQLite.")
    parser.add_argument("--run-id", default=None, help="Optional explicit SQLite run id.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    prepared = load_input_or_exit(args)
    if prepared is None:
        return 2
    config, batch = prepared

    report_path = args.report or default_report_path(config)
    csv_path = args.csv or default_csv_path(report_path)
    previous_path = Path(args.previous_report) if args.previous_report else Path(report_path)
    previous_report = None
    if previous_path.exists():
        try:
            previous_report = read_json(previous_path)
        except (OSError, ValueError) as error:
            return emit_json_error(
                "E_REPORT",
                f"Could not read previous report {previous_path}: {error}",
            )
    elif args.previous_report:
        return emit_json_error(
            "E_REPORT",
            f"Previous report does not exist: {previous_path}",
        )

    try:
        vectorized = vectorized_nms(batch, config)
        serial = serial_nms(batch, config)
        deviations = compute_count_deviations(batch, vectorized)
        report = build_comparison_report(batch, vectorized, serial, deviations)
    except ConfigError as error:
        return emit_config_error(error)

    if previous_report is None:
        rerun_check = {
            "status": "first_run",
            "consistent": None,
            "previous_report_path": None,
        }
    else:
        rerun_check = compare_reports(previous_report, report)
        rerun_check["previous_report_path"] = str(previous_path)
    report["rerun_check"] = rerun_check

    write_json_atomic(report_path, report)
    write_comparison_csv(csv_path, report["comparison_table"])

    run_id = None
    if not args.no_db:
        run_id = write_run_to_sqlite(
            args.db,
            batch,
            vectorized,
            deviations,
            run_id=args.run_id,
        )

    consistency = report["consistency"]
    payload = {
        "code": "OK",
        "config": config.as_dict(),
        "candidate_count": batch.candidate_count,
        "timing": report["timing"],
        "consistency": consistency,
        "count_deviations": report["count_deviations"],
        "rerun_check": rerun_check,
        "report_path": str(report_path),
        "csv_path": str(csv_path),
        "db_path": None if args.no_db else str(Path(args.db)),
        "run_id": run_id,
    }
    emit_json(payload)
    successful = (
        consistency["per_candidate_consistent"]
        and consistency["retained_sets_equal"]
        and consistency["prefilter_ledgers_equal"]
        and consistency["suppression_ledgers_equal"]
        and all(entry["deviation"] == 0 for entry in report["count_deviations"])
        and rerun_check.get("consistent") is not False
    )
    return 0 if successful else 1


def emit_json_error(code: str, message: str) -> int:
    from plankton_nms.cli_utils import emit_error

    return emit_error(code, message)


if __name__ == "__main__":
    sys.exit(main())
