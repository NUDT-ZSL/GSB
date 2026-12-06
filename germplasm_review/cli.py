from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import load_catalog
from .hierarchy import load_hierarchy, validate_hierarchy
from .pipeline import run_pipeline
from .storage import SQLiteStore


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _add_run_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("run", help="train, evaluate, predict, and persist pending applications")
    parser.add_argument("--data-dir", "--data", dest="data_dir", default="data")
    parser.add_argument("--historical")
    parser.add_argument("--pending")
    parser.add_argument("--catalog")
    parser.add_argument("--hierarchy")
    parser.add_argument("--db", "--database", dest="db", default="germplasm_review.sqlite3")
    parser.add_argument(
        "--report", "--report-path", "--output", dest="report", default="artifacts/run_report.json"
    )
    parser.add_argument("--validation-predictions", default="artifacts/validation_predictions.json")
    parser.add_argument("--validation-ratio", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--confidence", "--confidence-threshold", dest="confidence", type=float, default=0.60)
    parser.add_argument("--review-floor", "--review-probability-floor", dest="review_floor", type=float, default=0.10)
    parser.add_argument("--max-features", type=int, default=50000)
    parser.set_defaults(handler=_run)


def _add_validate_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "validate-hierarchy", help="validate hierarchy references, cycles, and exclusion symmetry"
    )
    parser.add_argument("--catalog", default="data/seed_catalog.json")
    parser.add_argument("--hierarchy", default="data/hierarchy_constraints.json")
    parser.set_defaults(handler=_validate)


def _add_query_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("query", help="read the latest persisted application and revisions")
    parser.add_argument("--db", default="germplasm_review.sqlite3")
    parser.add_argument("application_id")
    parser.set_defaults(handler=_query)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="germplasm-review",
        description="Offline germplasm preservation-application review tool",
    )
    subparsers = parser.add_subparsers(dest="command")
    _add_run_parser(subparsers)
    _add_validate_parser(subparsers)
    _add_query_parser(subparsers)
    return parser


def _resolved_run_paths(args: argparse.Namespace) -> dict[str, str]:
    data_dir = Path(args.data_dir)
    return {
        "historical_path": args.historical or str(data_dir / "historical_applications.json"),
        "pending_path": args.pending or str(data_dir / "pending_applications.json"),
        "catalog_path": args.catalog or str(data_dir / "seed_catalog.json"),
        "hierarchy_path": args.hierarchy or str(data_dir / "hierarchy_constraints.json"),
    }


def _run(args: argparse.Namespace) -> int:
    paths = _resolved_run_paths(args)
    report = run_pipeline(
        **paths,
        database_path=args.db,
        report_path=args.report,
        validation_predictions_path=args.validation_predictions,
        validation_ratio=args.validation_ratio,
        seed=args.seed,
        confidence_threshold=args.confidence,
        review_candidate_floor=args.review_floor,
        max_features=args.max_features,
    )
    _print_json(report)
    return 0 if report["status"] == "ok" else 2


def _validate(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.catalog)
    hierarchy = load_hierarchy(args.hierarchy)
    result = validate_hierarchy(catalog, hierarchy).as_dict()
    _print_json(result)
    return 0 if result["ok"] else 2


def _query(args: argparse.Namespace) -> int:
    with SQLiteStore(args.db) as store:
        application = store.query_application(args.application_id)
    if application is None:
        _print_json(
            {
                "status": "not_found",
                "business_code": "E_NOT_FOUND",
                "application_id": args.application_id,
                "database": str(Path(args.db).resolve()),
            }
        )
        return 1
    _print_json({"status": "ok", "application": application})
    return 0


def _normalize_default_command(argv: Sequence[str]) -> list[str]:
    known = {"run", "validate-hierarchy", "query", "-h", "--help"}
    args = list(argv)
    if not args:
        return ["run"]
    if args[0] not in known:
        return ["run", *args]
    return args


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = _normalize_default_command(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(arguments)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 0
    try:
        return int(args.handler(args))
    except Exception as error:  # CLI must return a machine-readable failure.
        _print_json(
            {
                "status": "error",
                "business_code": "E_ARGUMENT" if isinstance(error, (ValueError, FileNotFoundError)) else "E_RUNTIME",
                "error": f"{type(error).__name__}: {error}",
            }
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
