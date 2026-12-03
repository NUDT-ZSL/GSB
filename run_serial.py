#!/usr/bin/env python3
"""Run the per-box serial greedy suppression reference implementation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from plankton_nms.analysis import compute_count_deviations
from plankton_nms.cli_utils import (
    DEFAULT_DB_PATH,
    add_batch_arguments,
    add_config_arguments,
    emit_config_error,
    emit_json,
    load_input_or_exit,
)
from plankton_nms.config import ConfigError
from plankton_nms.operators import serial_nms
from plankton_nms.persistence import write_run_to_sqlite
from plankton_nms.reporting import write_json_atomic


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_config_arguments(parser)
    add_batch_arguments(parser)
    parser.add_argument("--db", default=DEFAULT_DB_PATH, help="SQLite ledger path.")
    parser.add_argument("--no-db", action="store_true", help="Do not write SQLite.")
    parser.add_argument("--run-id", default=None, help="Optional explicit SQLite run id.")
    parser.add_argument("--output-json", default=None, help="Optional full result JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    prepared = load_input_or_exit(args)
    if prepared is None:
        return 2
    config, batch = prepared

    try:
        result = serial_nms(batch, config)
        deviations = compute_count_deviations(batch, result)
    except ConfigError as error:
        return emit_config_error(error)

    run_id = None
    if not args.no_db:
        run_id = write_run_to_sqlite(
            args.db,
            batch,
            result,
            deviations,
            run_id=args.run_id,
        )

    payload = result.summary()
    payload.update(
        {
            "code": "OK",
            "batch_source": args.input or "synthetic",
            "truth_count_by_category": {
                str(k): v for k, v in batch.truth_count_by_category().items()
            },
            "count_deviations": [entry.as_dict() for entry in deviations],
            "db_path": None if args.no_db else str(Path(args.db)),
            "run_id": run_id,
        }
    )
    if args.output_json:
        write_json_atomic(args.output_json, payload)
        payload["output_json"] = str(args.output_json)
    emit_json(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
