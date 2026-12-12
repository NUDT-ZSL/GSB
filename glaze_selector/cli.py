from __future__ import annotations

import argparse
import json
import resource
import sqlite3
import sys
import time
from pathlib import Path

from .engine import Selector
from .loader import InputError, load_batch
from .storage import write_result_with_batch
from .verify import validate_database, verify_result


def _peak_rss_mib() -> float:
    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # Linux reports KiB; macOS reports bytes.
    if sys.platform == "darwin":
        value /= 1024.0 * 1024.0
    else:
        value /= 1024.0
    return value


def _write_json(path: str | Path, payload: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def _json_safe(value):
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def command_run(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    batch = load_batch(
        args.input,
        recipes_path=args.recipes,
        samples_path=args.samples,
        materials_path=args.materials,
        demands_path=args.demands,
        config_path=args.config,
    )
    selector = Selector(
        batch,
        shortlist_size=args.shortlist_size,
        rejection_limit=args.rejection_limit,
    )
    result = selector.run(elapsed_seconds=0.0, peak_rss_mib=0.0)
    db_path = Path(args.db)
    json_path = Path(args.json)
    summary_path = Path(args.summary)
    result.elapsed_seconds = time.perf_counter() - started
    result.peak_rss_mib = _peak_rss_mib()
    storage_summary = write_result_with_batch(
        result, batch, db_path=db_path, json_path=json_path
    )
    elapsed = time.perf_counter() - started
    peak = _peak_rss_mib()
    result.elapsed_seconds = elapsed
    result.peak_rss_mib = peak
    with sqlite3.connect(db_path) as connection:
        connection.executemany(
            "UPDATE run_meta SET value_json = ? WHERE key = ?",
            [
                (json.dumps(elapsed), "elapsed_seconds"),
                (json.dumps(peak), "peak_rss_mib"),
            ],
        )
        connection.commit()
    database_checks = validate_database(db_path)
    source_checks = verify_result(result, batch) if args.deep_verify else None
    performance = (
        source_checks["performance"]
        if source_checks is not None
        else _performance(peak, elapsed)
    )
    summary = {
        "run": {
            "elapsed_seconds": elapsed,
            "peak_rss_mib": peak,
            "performance": performance,
            "material_count": result.material_count,
            "recipe_count": result.recipe_count,
            "sample_count": result.sample_count,
            "component_rows": result.component_rows,
            "demand_count": len(result.demand_results),
            "source_files": result.source_files,
        },
        "outputs": {
            "sqlite": str(db_path),
            "json": str(json_path),
        },
        "storage_summary": storage_summary,
        "database_acceptance": database_checks,
        "source_acceptance": source_checks,
        "passed": bool(
            database_checks.get("passed")
            and performance.get("passed")
            and (source_checks is None or source_checks.get("passed"))
        ),
    }
    _write_json(summary_path, _json_safe(summary))
    print(
        json.dumps(
            _json_safe(
                {
                    "db": str(db_path),
                    "json": str(json_path),
                    "summary": str(summary_path),
                    "elapsed_seconds": elapsed,
                    "peak_rss_mib": peak,
                    "passed": summary["passed"],
                }
            ),
            ensure_ascii=False,
        )
    )
    return 0 if summary["passed"] else 2


def _performance(peak_memory_mib: float, elapsed_seconds: float) -> dict:
    if elapsed_seconds <= 90.0:
        return {
            "tier": "fast",
            "peak_memory_limit_mib": 512.0,
            "passed": peak_memory_mib <= 512.0,
        }
    if elapsed_seconds <= 150.0:
        return {
            "tier": "balanced",
            "peak_memory_limit_mib": 384.0,
            "passed": peak_memory_mib <= 384.0,
        }
    return {
        "tier": "over_budget",
        "peak_memory_limit_mib": 0.0,
        "passed": False,
    }


def command_validate(args: argparse.Namespace) -> int:
    result = validate_database(args.db)
    payload = {"db": args.db, "acceptance": result, "passed": result["passed"]}
    if args.output:
        _write_json(args.output, payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if result["passed"] else 2


def command_query(args: argparse.Namespace) -> int:
    connection = sqlite3.connect(args.db)
    connection.row_factory = sqlite3.Row
    try:
        if args.target == "evidence":
            rows = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT recipe_id, sample_id, batch_id, selection_rank
                    FROM recipe_evidence
                    WHERE recipe_id = ?
                    ORDER BY selection_rank
                    """,
                    (args.recipe,),
                )
            ]
        elif args.target == "recipe":
            row = connection.execute(
                "SELECT * FROM recipes WHERE recipe_id = ?", (args.recipe,)
            ).fetchone()
            rows = [] if row is None else [dict(row)]
        elif args.target == "demand":
            demand = connection.execute(
                "SELECT * FROM demands WHERE demand_id = ?", (args.demand,)
            ).fetchone()
            rankings = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM rankings
                    WHERE demand_id = ?
                    ORDER BY preference, position
                    """,
                    (args.demand,),
                )
            ]
            rejections = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM rejections WHERE demand_id = ? ORDER BY position",
                    (args.demand,),
                )
            ]
            relaxations = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM relaxations WHERE demand_id = ? ORDER BY constraint_name",
                    (args.demand,),
                )
            ]
            rows = [
                {
                    "demand": None if demand is None else dict(demand),
                    "rankings": rankings,
                    "rejections": rejections,
                    "relaxations": relaxations,
                }
            ]
        else:
            rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM rankings WHERE recipe_id = ? ORDER BY demand_id, preference, position",
                    (args.recipe,),
                )
            ]
    finally:
        connection.close()
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glaze-selector",
        description="Offline constraint-first glaze recipe selection kernel",
    )
    subparsers = parser.add_subparsers(dest="command")

    run = subparsers.add_parser("run", help="load local data, select recipes, and write results")
    run.add_argument(
        "input",
        nargs="?",
        default=".",
        help="input directory, manifest JSON, or bundle file",
    )
    run.add_argument("--input-dir", dest="input", help="alias for the positional input directory")
    run.add_argument("--recipes")
    run.add_argument("--samples")
    run.add_argument("--materials")
    run.add_argument("--demands")
    run.add_argument("--config")
    run.add_argument("--db", default="glaze_results.sqlite3")
    run.add_argument("--json", default="glaze_results.json")
    run.add_argument("--summary", default="glaze_summary.json")
    run.add_argument("--shortlist-size", type=int, default=20)
    run.add_argument("--rejection-limit", type=int, default=28)
    run.add_argument(
        "--deep-verify",
        action="store_true",
        help="recheck every cited sample against source rows (extra time and memory)",
    )
    run.set_defaults(func=command_run)

    validate = subparsers.add_parser("validate", help="recompute SQLite-visible invariants")
    validate.add_argument("--db", default="glaze_results.sqlite3")
    validate.add_argument("--output")
    validate.set_defaults(func=command_validate)

    query = subparsers.add_parser("query", help="query recipes, evidence, demands, or rankings")
    query.add_argument("target", choices=("evidence", "recipe", "rankings", "demand"))
    query.add_argument("--db", default="glaze_results.sqlite3")
    query.add_argument("--recipe")
    query.add_argument("--demand")
    query.set_defaults(func=command_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        # Convenient local invocation: discover the four tables in the current
        # directory and run immediately.
        for name in ("db", "json", "summary", "shortlist_size", "rejection_limit", "deep_verify"):
            setattr(
                args,
                name,
                {
                    "db": "glaze_results.sqlite3",
                    "json": "glaze_results.json",
                    "summary": "glaze_summary.json",
                    "shortlist_size": 20,
                    "rejection_limit": 28,
                    "deep_verify": False,
                }[name],
            )
        args.input = "."
        args.recipes = args.samples = args.materials = args.demands = args.config = None
        args.func = command_run
    try:
        return int(args.func(args))
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
