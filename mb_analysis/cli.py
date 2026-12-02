from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .data import (
    generate_dataset,
    load_dataset,
    write_dataset,
    write_manifest,
)
from .engine import run_analysis
from .errors import AnalysisError, DataError, QueryError
from .store import ResultStore


def _json_print(payload: dict[str, Any], stream: Any = None) -> None:
    print(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False),
        file=stream or sys.stdout,
    )


def _add_data_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data",
        "--dataset",
        dest="data",
        default="sample_dataset.json",
        help="columnar dataset JSON file",
    )
    parser.add_argument(
        "--expressions",
        default=None,
        help="optional expression-set JSON overriding the dataset expressions",
    )
    parser.add_argument(
        "--db",
        default="analysis.db",
        help="SQLite database path",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261203,
        help="seed used only when --generate-if-missing creates a dataset",
    )
    parser.add_argument("--batches", "--batch-count", type=int, default=4)
    parser.add_argument("--frames", "--frame-count", type=int, default=64)
    parser.add_argument(
        "--generate-if-missing",
        action="store_true",
        help="create a deterministic sample dataset when --data does not exist",
    )
    parser.add_argument(
        "--report",
        default=None,
        help="optional path for the JSON report",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="motion-fold",
        description=(
            "Motion-capture expression constant folding, vectorized evaluation, "
            "plan reuse, comparison, and SQLite accounting"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate",
        aliases=["gen"],
        help="generate deterministic sample batches and expressions",
    )
    generate.add_argument("--seed", type=int, default=20261203)
    generate.add_argument("--batches", "--batch-count", type=int, default=4)
    generate.add_argument("--frames", "--frame-count", type=int, default=64)
    generate.add_argument(
        "-o",
        "--output",
        "--out",
        default="sample_dataset.json",
        help="dataset output path",
    )
    generate.add_argument(
        "--manifest",
        default=None,
        help="manifest output path (default: <output>.manifest.json)",
    )
    generate.add_argument(
        "--expressions",
        default=None,
        help="optional expression-set JSON to embed",
    )
    generate.add_argument(
        "--report",
        default=None,
        help="optional path for the JSON report",
    )

    evaluate = subparsers.add_parser(
        "evaluate",
        aliases=["eval", "fold", "fold-eval", "run"],
        help="fold expressions, evaluate folded and baseline plans, persist accounts",
    )
    _add_data_options(evaluate)

    compare = subparsers.add_parser(
        "compare",
        aliases=["compare-cost", "run-compare"],
        help="evaluate both plans and emit per-batch/per-expression cost comparison",
    )
    _add_data_options(compare)

    query = subparsers.add_parser(
        "query",
        aliases=["ledger"],
        help="query fold records, plan reuse, node accounts, and batch results",
    )
    query.add_argument("--db", default="analysis.db")
    query.add_argument("--snapshot", "--snapshot-id", dest="snapshot", default=None)
    query.add_argument(
        "--expression",
        "--expression-id",
        dest="expression_id",
        default=None,
    )
    query.add_argument("--batch", "--batch-id", dest="batch_id", default=None)
    query.add_argument(
        "--omit-values",
        action="store_true",
        help="return result lengths instead of whole value and mask arrays",
    )
    query.add_argument("--report", default=None)
    return parser


def _write_report_if_needed(report: dict[str, Any], path: str | None) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def _load_or_generate(args: argparse.Namespace) -> Any:
    data_path = Path(args.data)
    if not data_path.exists():
        if not args.generate_if_missing:
            raise DataError(
                f"dataset file not found: {data_path}; run the generate subcommand first "
                "or pass --generate-if-missing"
            )
        dataset = generate_dataset(
            seed=args.seed,
            batches=args.batches,
            frames=args.frames,
        )
        write_dataset(dataset, data_path)
    return load_dataset(data_path, expressions_path=args.expressions)


def _command_generate(args: argparse.Namespace) -> int:
    expressions = None
    if args.expressions:
        raw = json.loads(Path(args.expressions).read_text(encoding="utf-8"))
        expressions = raw
    dataset = generate_dataset(
        seed=args.seed,
        batches=args.batches,
        frames=args.frames,
        expressions=expressions,
    )
    file_digest = write_dataset(dataset, args.output)
    manifest_path = args.manifest or f"{args.output}.manifest.json"
    write_manifest(
        dataset,
        args.output,
        manifest_path,
        file_digest=file_digest,
        seed=args.seed,
        batches=args.batches,
        frames=args.frames,
    )
    report = {
        "ok": True,
        "command": "generate",
        "output": args.output,
        "manifest": manifest_path,
        "dataset_file_sha256": file_digest,
        "snapshot_id": dataset.snapshot_id,
        "expression_digest": dataset.expression_digest,
        "batches_digest": dataset.batches_digest,
        "seed": args.seed,
        "batch_count": len(dataset.batches),
        "expression_count": len(dataset.expressions),
        "frames_per_batch": args.frames,
    }
    _write_report_if_needed(report, getattr(args, "report", None))
    _json_print(report)
    return 0


def _command_analysis(args: argparse.Namespace, command: str) -> int:
    dataset = _load_or_generate(args)
    report, _, _ = run_analysis(dataset, command=command, db_path=args.db)
    _write_report_if_needed(report, args.report)
    _json_print(report)
    return 0


def _command_query(args: argparse.Namespace) -> int:
    store = ResultStore(args.db)
    try:
        report = store.query(
            snapshot_id=args.snapshot,
            expression_id=args.expression_id,
            batch_id=args.batch_id,
            include_values=not args.omit_values,
        )
    finally:
        store.close()
    _write_report_if_needed(report, args.report)
    _json_print(report)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in {"generate", "gen"}:
            return _command_generate(args)
        if args.command in {
            "evaluate",
            "eval",
            "fold",
            "fold-eval",
            "run",
        }:
            return _command_analysis(args, "evaluate")
        if args.command in {"compare", "compare-cost", "run-compare"}:
            return _command_analysis(args, "compare")
        if args.command in {"query", "ledger"}:
            return _command_query(args)
        parser.error(f"unknown command {args.command!r}")
    except AnalysisError as exc:
        _json_print(exc.to_payload(), stream=sys.stderr)
        return exc.exit_code
    except sqlite3.Error as exc:
        error = QueryError(f"SQLite operation failed: {exc}")
        _json_print(error.to_payload(), stream=sys.stderr)
        return error.exit_code
    except (json.JSONDecodeError, OverflowError, ValueError, OSError) as exc:
        error = DataError(str(exc))
        _json_print(error.to_payload(), stream=sys.stderr)
        return error.exit_code
    return 0
