"""Command-line interface for the aquaculture kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .generate import DEFAULT_SEED, generate_sample, main as generate_main
from .io_utils import write_csv
from .pipeline import HISTORY_FIELDS, run_pipeline
from .storage import Storage

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description="Assign buoy reports to capacity segments and aggregate event-time windows.",
    )
    parser.add_argument("--input-dir", required=True, help="Directory containing CSV/JSON inputs")
    parser.add_argument("--batch-id", required=True, help="Stable batch identifier for outputs and SQLite")
    parser.add_argument("--output-dir", default=None, help="Result directory (default: outputs/<batch-id>)")
    parser.add_argument(
        "--db-path",
        default=str(PROJECT_ROOT / "data" / "aquafarm.sqlite3"),
        help="SQLite database path (default: repository data/aquafarm.sqlite3)",
    )
    parser.add_argument("--no-db", action="store_true", help="Do not write SQLite persistence")
    parser.add_argument(
        "--generate-sample",
        dest="generate_sample",
        action="store_true",
        help="Force deterministic sample generation in --input-dir before running",
    )
    parser.add_argument(
        "--no-generate-sample",
        dest="generate_sample",
        action="store_false",
        help="Do not auto-generate even if input files are missing",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Seed for --generate-sample")
    parser.set_defaults(generate_sample=None)
    return parser


def run_command(argv: Sequence[str] | None = None) -> int:
    parser = build_run_parser()
    args = parser.parse_args(argv)

    input_dir = Path(args.input_dir)
    if args.output_dir is None:
        args.output_dir = str(PROJECT_ROOT / "data" / "output" / args.batch_id)
    should_generate = args.generate_sample is True or (
        args.generate_sample is None and not (input_dir / "reports.csv").exists()
    )
    if should_generate:
        generate_sample(input_dir, args.seed)

    summary = run_pipeline(
        input_dir=input_dir,
        batch_id=args.batch_id,
        output_dir=args.output_dir,
        db_path=None if args.no_db else args.db_path,
        persist=not args.no_db,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def history_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare persisted segment metrics across batches")
    parser.add_argument("--db-path", default=str(PROJECT_ROOT / "data" / "aquafarm.sqlite3"))
    parser.add_argument("--site", default=None)
    parser.add_argument("--segment", default=None)
    parser.add_argument("--output-file", default=None, help="Optional CSV output path")
    args = parser.parse_args(argv)

    storage = Storage(args.db_path)
    try:
        rows = storage.segment_history(site_id=args.site, segment_id=args.segment)
        batches = storage.list_batches()
        rejected = storage.rejected_batches()
    finally:
        storage.close()

    if args.output_file:
        write_csv(Path(args.output_file), rows, HISTORY_FIELDS)
        print(f"wrote history comparison to {args.output_file} ({len(rows)} rows)")
    else:
        print(json.dumps({"batches": batches, "history": rows, "rejected_attempts": rejected}, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "history":
        return history_command(arguments[1:])
    if arguments and arguments[0] == "generate":
        return generate_main(arguments[1:])
    if arguments and arguments[0] == "run":
        return run_command(arguments[1:])
    return run_command(arguments)
