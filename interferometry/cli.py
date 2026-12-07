from __future__ import annotations

import argparse
import json
from pathlib import Path

from .constants import DEFAULT_SEED
from .database import database_inventory, latest_run_id, read_batch
from .generator import generate_all
from .pipeline import run_pipeline
from .reproduce import reproduce_twice


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="interferometry",
        description="Offline interferometry sample construction and calibration alignment.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate seeded measurement and calibration data.")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--data-dir", default="data")

    build = subparsers.add_parser("build", help="Run dedup, snapshots, upgrade, evaluation, audit and SQLite write.")
    build.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build.add_argument("--data-dir", default="data")
    build.add_argument("--out-dir", default="outputs")
    build.add_argument("--run-id", default="RUN-MAIN")
    build.add_argument("--no-db", action="store_true")

    reproduce = subparsers.add_parser("reproduce", help="Regenerate data twice and compare all business artifacts.")
    reproduce.add_argument("--seed", type=int, default=DEFAULT_SEED)
    reproduce.add_argument("--out-dir", default="outputs")

    readback = subparsers.add_parser("read-batch", help="Read a historical batch and mark stale calibration conclusions.")
    readback.add_argument("--db", default="outputs/interferometry.sqlite")
    readback.add_argument("--run-id", default=None)
    readback.add_argument("--current-versions", default="data/calibration_versions_updated.json")
    readback.add_argument("--read-at", default="2026-04-10T00:00:00+08:00")
    readback.add_argument("--output", default="outputs/history_readback.json")

    inventory = subparsers.add_parser("db-inventory", help="Show SQLite row counts.")
    inventory.add_argument("--db", default="outputs/interferometry.sqlite")

    all_command = subparsers.add_parser("all", help="Generate, build, reproduce, and run historical readback.")
    all_command.add_argument("--seed", type=int, default=DEFAULT_SEED)
    all_command.add_argument("--data-dir", default="data")
    all_command.add_argument("--out-dir", default="outputs")
    all_command.add_argument("--run-id", default="RUN-MAIN")
    return parser


def _print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        manifest = generate_all(args.data_dir, seed=args.seed)
        _print({"generated": True, "seed": args.seed, "expected": manifest["expected"]})
        return 0
    if args.command == "build":
        manifest = run_pipeline(
            data_dir=args.data_dir,
            out_dir=args.out_dir,
            seed=args.seed,
            write_database=not args.no_db,
            run_id=args.run_id,
        )
        _print(manifest["summary"])
        return 0
    if args.command == "reproduce":
        comparison = reproduce_twice(
            seed=args.seed,
            output_path=Path(args.out_dir) / "reproducibility.json",
        )
        _print(
            {
                "identical": comparison["identical"],
                "first_difference": comparison["first_difference"],
                "checks": [
                    {"name": check["name"], "identical": check["identical"]}
                    for check in comparison["checks"]
                ],
            }
        )
        return 0 if comparison["identical"] else 1
    if args.command == "read-batch":
        report = read_batch(
            db_path=args.db,
            current_versions_path=args.current_versions,
            run_id=args.run_id or latest_run_id(args.db),
            read_at=args.read_at,
            output_path=args.output,
        )
        _print(
            {
                "run_id": report["run_id"],
                "calibration_table_updated": report["calibration_table_updated"],
                "stale_binding_count": report["stale_binding_count"],
                "stale_evaluations": report["stale_evaluations"],
                "stale_conclusions": report["stale_conclusions"],
            }
        )
        return 0
    if args.command == "db-inventory":
        _print(database_inventory(args.db))
        return 0
    if args.command == "all":
        generate_all(args.data_dir, seed=args.seed)
        manifest = run_pipeline(
            data_dir=args.data_dir,
            out_dir=args.out_dir,
            seed=args.seed,
            write_database=True,
            run_id=args.run_id,
        )
        comparison = reproduce_twice(
            seed=args.seed,
            output_path=Path(args.out_dir) / "reproducibility.json",
        )
        readback = read_batch(
            db_path=Path(args.out_dir) / "interferometry.sqlite",
            current_versions_path=Path(args.data_dir) / "calibration_versions_updated.json",
            run_id=args.run_id,
            output_path=Path(args.out_dir) / "history_readback.json",
        )
        _print(
            {
                "build_summary": manifest["summary"],
                "reproducibility_identical": comparison["identical"],
                "reproducibility_first_difference": comparison["first_difference"],
                "readback_stale_binding_count": readback["stale_binding_count"],
                "readback_stale_conclusions": readback["stale_conclusions"],
            }
        )
        return 0 if comparison["identical"] else 1
    parser.error("unknown command")
    return 2

