"""Command-line interface for the offline workbench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .db import export_run_artifacts, inspect_family
from .generator import generate_dataset
from .io_utils import write_json
from .pipeline import DEFAULT_CONFIG, run_workbench
from .verify import verify_dataset


def _bucket_edges(value: str) -> list[int]:
    edges = [int(part.strip()) for part in value.split(",") if part.strip()]
    if not edges:
        raise argparse.ArgumentTypeError("at least one bucket edge is required")
    return edges


def _config_from_args(args: argparse.Namespace) -> dict[str, Any]:
    config = {}
    if getattr(args, "bucket_edges", None):
        config["bucket_edges"] = args.bucket_edges
    if getattr(args, "confidence", None) is not None:
        config["confidence"] = args.confidence
    if getattr(args, "min_bucket_samples", None) is not None:
        config["min_bucket_samples"] = args.min_bucket_samples
    if getattr(args, "ridge_lambda", None) is not None:
        config["ridge_lambda"] = args.ridge_lambda
    if getattr(args, "review_min_support", None) is not None:
        config["review_min_support"] = args.review_min_support
    return config


def _add_model_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--bucket-edges",
        type=_bucket_edges,
        default=list(DEFAULT_CONFIG["bucket_edges"]),
        help="comma-separated inclusive position bucket edges (default: 2,5,10)",
    )
    parser.add_argument(
        "--confidence",
        type=float,
        default=DEFAULT_CONFIG["confidence"],
    )
    parser.add_argument(
        "--min-bucket-samples",
        type=int,
        default=DEFAULT_CONFIG["min_bucket_samples"],
    )
    parser.add_argument(
        "--ridge-lambda",
        type=float,
        default=DEFAULT_CONFIG["ridge_lambda"],
    )


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rank-workbench",
        description=(
            "Offline cross-language relevance re-ranking with randomized-"
            "exposure propensity correction"
        ),
    )
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate deterministic synthetic sessions and truth"
    )
    generate_parser.add_argument("--seed", type=int, default=20261208)
    generate_parser.add_argument("--out", required=True)
    generate_parser.add_argument("--families", type=int, default=8)
    generate_parser.add_argument("--documents-per-family", type=int, default=10)
    generate_parser.add_argument("--sessions-per-family", type=int, default=34)
    generate_parser.add_argument("--random-exposure-ratio", type=float, default=0.42)
    generate_parser.add_argument("--missing-click-ratio", type=float, default=0.05)

    run_parser = subparsers.add_parser(
        "run", help="ingest, estimate, score, rerank, evaluate, and persist"
    )
    run_parser.add_argument("--sessions", required=True)
    run_parser.add_argument("--documents", required=True)
    run_parser.add_argument("--random-exposures")
    run_parser.add_argument("--db", required=True)
    run_parser.add_argument("--out", required=True)
    run_parser.add_argument("--seed", type=int)
    run_parser.add_argument("--run-id")
    _add_model_options(run_parser)

    reload_parser = subparsers.add_parser(
        "reload", help="export a persisted run and verify field equality"
    )
    reload_parser.add_argument("--db", required=True)
    reload_parser.add_argument("--run-id", required=True)
    reload_parser.add_argument("--out", required=True)

    inspect_parser = subparsers.add_parser(
        "inspect", help="inspect a query family's scores and weighted samples"
    )
    inspect_parser.add_argument("--db", required=True)
    inspect_parser.add_argument("--run-id", required=True)
    inspect_parser.add_argument("--family", required=True)
    inspect_parser.add_argument("--out")

    verify_parser = subparsers.add_parser(
        "verify", help="run generator-truth and SQLite reload acceptance checks"
    )
    verify_parser.add_argument("--dataset", required=True)
    verify_parser.add_argument("--db", required=True)
    verify_parser.add_argument("--out", required=True)
    verify_parser.add_argument("--reload-dir")
    verify_parser.add_argument("--seed", type=int)
    _add_model_options(verify_parser)

    demo_parser = subparsers.add_parser(
        "demo", help="generate the bundled demonstration and run all checks"
    )
    demo_parser.add_argument("--root", default="artifacts")
    demo_parser.add_argument("--seed", type=int, default=20261208)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            truth = generate_dataset(
                args.out,
                seed=args.seed,
                families=args.families,
                documents_per_family=args.documents_per_family,
                sessions_per_family=args.sessions_per_family,
                random_exposure_ratio=args.random_exposure_ratio,
                missing_click_ratio=args.missing_click_ratio,
            )
            _print_json(
                {
                    "out": args.out,
                    "seed": truth["seed"],
                    "random_exposure_count": truth["random_exposure_count"],
                    "all_exposure_count": truth["all_exposure_count"],
                }
            )
            return 0

        if args.command == "run":
            result = run_workbench(
                args.sessions,
                args.documents,
                args.db,
                args.out,
                random_exposures_path=args.random_exposures,
                config=_config_from_args(args),
                seed=args.seed,
                run_id=args.run_id,
            )
            _print_json(
                {
                    "run_id": result["run_id"],
                    "summary": result["summary"],
                    "database": args.db,
                    "output_dir": args.out,
                }
            )
            return 0

        if args.command == "reload":
            artifacts = export_run_artifacts(args.db, args.run_id, args.out)
            _print_json(
                {
                    "run_id": args.run_id,
                    "output_dir": args.out,
                    "artifacts": sorted(artifacts),
                }
            )
            return 0

        if args.command == "inspect":
            result = inspect_family(args.db, args.run_id, args.family)
            if args.out:
                write_json(args.out, result)
            _print_json(result)
            return 0

        if args.command == "verify":
            config = _config_from_args(args)
            result = verify_dataset(
                args.dataset,
                args.db,
                args.out,
                reload_dir=args.reload_dir,
                seed=args.seed,
                config=config,
            )
            _print_json(
                {
                    "passed": result["passed"],
                    "run_id": result["run_id"],
                    "verification": str(Path(args.out) / "verification.json"),
                }
            )
            return 0 if result["passed"] else 1

        if args.command == "demo":
            root = Path(args.root)
            dataset_dir = root / "sample_data"
            run_dir = root / "demo_run"
            db_path = root / "workbench.sqlite3"
            truth = generate_dataset(dataset_dir, seed=args.seed)
            verification = verify_dataset(
                dataset_dir,
                db_path,
                run_dir,
                reload_dir=run_dir / "reloaded",
                seed=args.seed,
            )
            _print_json(
                {
                    "passed": verification["passed"],
                    "seed": truth["seed"],
                    "run_id": verification["run_id"],
                    "database": str(db_path),
                    "run_dir": str(run_dir),
                    "verification": str(run_dir / "verification.json"),
                }
            )
            return 0 if verification["passed"] else 1

        parser.error(f"unknown command: {args.command}")
    except (KeyError, ValueError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
