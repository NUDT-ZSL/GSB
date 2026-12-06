from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

from .generator import (
    DEFAULT_DATASET_CONFIG,
    generate_dataset,
    load_dataset_bundle,
    save_dataset_bundle,
)
from .ledger import Ledger, SchemeVersionConflict
from .models import DatasetConfig, ScheduleConfig
from .report import build_run_report, save_report
from .validation import validate_dataset


def _load_dataset_config(path: str | None, seed: int | None):
    if path is None:
        config = DEFAULT_DATASET_CONFIG
    else:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        config = DatasetConfig.from_dict(payload)
    if seed is not None:
        config = replace(config, seed=seed)
    return config


def _build_schedule(args: argparse.Namespace) -> ScheduleConfig:
    return ScheduleConfig(
        scheme_version=args.scheme_version,
        block_rows=args.block_rows,
        block_cols=args.block_cols,
        block_padding_threshold=args.block_padding_threshold,
        merge_size_ratio_threshold=args.merge_size_ratio_threshold,
        merge_max_rows=args.merge_max_rows,
        merge_max_groups=args.merge_max_groups,
        rtol=args.rtol,
        atol=args.atol,
        benchmark_warmups=args.benchmark_warmups,
        benchmark_repeats=args.benchmark_repeats,
    )


def _emit(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


def _run_command(args: argparse.Namespace) -> int:
    output_dir = Path(args.out)
    output_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = Path(args.ledger) if args.ledger else output_dir / "ledger.sqlite3"
    schedule = _build_schedule(args)
    if args.manifest:
        dataset = load_dataset_bundle(args.manifest, args.arrays)
        bundle_paths = {
            "manifest_path": str(Path(args.manifest)),
            "dataset_path": (
                str(Path(args.arrays))
                if args.arrays
                else str(Path(args.manifest).parent / "dataset.npz")
            ),
        }
    else:
        config = _load_dataset_config(args.config, args.seed)
        dataset = generate_dataset(config)
        bundle_paths = save_dataset_bundle(dataset, output_dir)
    validation = validate_dataset(dataset)
    schedule_errors = schedule.validate()
    if schedule_errors:
        raise ValueError("invalid schedule: " + "; ".join(schedule_errors))
    report = build_run_report(dataset, validation, schedule)
    if args.manifest:
        report["input_fingerprint"] = dataset.fingerprint

    with Ledger(ledger_path) as ledger:
        ledger_result = ledger.write_run(report)

    file_paths = {
        **bundle_paths,
        **save_report(report, output_dir),
        "ledger_path": str(ledger_path),
    }
    comparison = report["strategy_comparison"]
    summary = {
        "status": "ok",
        "ledger": ledger_result,
        "output_dir": str(output_dir),
        "input_fingerprint": dataset.fingerprint,
        "group_counts": {
            "total": len(dataset.specs),
            "valid": len(validation.valid_groups),
            "invalid": len(set(validation.invalid_groups)),
        },
        "load_error_count": len(validation.errors),
        "adaptive_plan": {
            "intra_group_block": sum(
                plan["strategy"] == "intra_group_block"
                for plan in report["plan_table"]
            ),
            "inter_group_merge": sum(
                plan["strategy"] == "inter_group_merge"
                for plan in report["plan_table"]
            ),
            "whole_group_pad": sum(
                plan["strategy"] == "whole_group_pad"
                for plan in report["plan_table"]
            ),
        },
        "highest_padding_group": report["highest_padding_group"],
        "verification": {
            "consistent": report["verification"]["consistent"],
            "groups_out_of_tolerance": report["verification"][
                "groups_out_of_tolerance"
            ],
            "max_relative_error": report["verification"]["max_relative_error"],
            "first_mismatch": report["verification"]["first_mismatch"],
        },
        "recommended_strategy": comparison["recommended_strategy"],
        "recommendation": report["recommended_config"]["rationale"],
        "paths": file_paths,
    }
    _emit(summary)
    return 0


def _generate_command(args: argparse.Namespace) -> int:
    config = _load_dataset_config(args.config, args.seed)
    dataset = generate_dataset(config)
    paths = save_dataset_bundle(dataset, args.out)
    _emit(
        {
            "status": "ok",
            "fingerprint": dataset.fingerprint,
            "groups": len(dataset.specs),
            "paths": paths,
        }
    )
    return 0


def _query_command(args: argparse.Namespace) -> int:
    if not args.group and not args.strategy:
        raise ValueError("query requires --group and/or --strategy")
    with Ledger(args.ledger) as ledger:
        if args.group:
            payload = ledger.query_group(
                args.group,
                scheme_version=args.scheme_version,
                strategy=args.strategy,
            )
            if payload is None:
                _emit(
                    {
                        "status": "not_found",
                        "group_id": args.group,
                        "scheme_version": args.scheme_version,
                        "strategy": args.strategy,
                    }
                )
                return 1
            _emit({"status": "ok", "group": payload})
            return 0
        payload = ledger.query_strategy(
            args.strategy, scheme_version=args.scheme_version
        )
        if payload is None:
            _emit(
                {
                    "status": "not_found",
                    "strategy": args.strategy,
                    "scheme_version": args.scheme_version,
                }
            )
            return 1
        _emit({"status": "ok", "strategy": payload})
        return 0


def _runs_command(args: argparse.Namespace) -> int:
    with Ledger(args.ledger) as ledger:
        _emit({"status": "ok", "runs": ledger.list_runs()})
    return 0


def _add_shared_run_arguments(parser: argparse.ArgumentParser) -> None:
    defaults = ScheduleConfig()
    parser.add_argument("--out", default="artifacts/latest", help="output directory")
    parser.add_argument("--ledger", default=None, help="SQLite ledger path")
    parser.add_argument(
        "--scheme-version", default="adaptive-v1", help="immutable plan version"
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--block-rows", type=int, default=defaults.block_rows)
    parser.add_argument("--block-cols", type=int, default=defaults.block_cols)
    parser.add_argument(
        "--block-padding-threshold",
        type=float,
        default=defaults.block_padding_threshold,
    )
    parser.add_argument(
        "--merge-size-ratio-threshold",
        type=float,
        default=defaults.merge_size_ratio_threshold,
    )
    parser.add_argument(
        "--merge-max-rows", type=int, default=defaults.merge_max_rows
    )
    parser.add_argument(
        "--merge-max-groups", type=int, default=defaults.merge_max_groups
    )
    parser.add_argument("--rtol", type=float, default=defaults.rtol)
    parser.add_argument("--atol", type=float, default=defaults.atol)
    parser.add_argument(
        "--benchmark-warmups",
        type=int,
        default=defaults.benchmark_warmups,
    )
    parser.add_argument(
        "--benchmark-repeats",
        type=int,
        default=defaults.benchmark_repeats,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alias-kernel",
        description=(
            "Deterministic local grouped sparse similarity kernel for artwork "
            "alias matching"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="generate/load inputs, execute, verify, and persist a run"
    )
    _add_shared_run_arguments(run_parser)
    run_parser.add_argument(
        "--config",
        default=None,
        help="dataset config JSON; default uses built-in boundary dataset",
    )
    run_parser.add_argument(
        "--manifest", default=None, help="load a saved input_manifest.json"
    )
    run_parser.add_argument(
        "--arrays", default=None, help="load a saved dataset.npz (with --manifest)"
    )
    run_parser.set_defaults(func=_run_command)

    generate_parser = subparsers.add_parser(
        "generate", help="write a deterministic dataset bundle only"
    )
    generate_parser.add_argument("--out", default="artifacts/dataset")
    generate_parser.add_argument("--config", default=None)
    generate_parser.add_argument("--seed", type=int, default=None)
    generate_parser.set_defaults(func=_generate_command)

    query_parser = subparsers.add_parser(
        "query", help="read a group or strategy choice back from SQLite"
    )
    query_parser.add_argument("--ledger", required=True)
    query_parser.add_argument("--group", default=None)
    query_parser.add_argument("--strategy", default=None)
    query_parser.add_argument("--scheme-version", default=None)
    query_parser.set_defaults(func=_query_command)

    runs_parser = subparsers.add_parser("runs", help="list ledger runs")
    runs_parser.add_argument("--ledger", required=True)
    runs_parser.set_defaults(func=_runs_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SchemeVersionConflict as exc:
        _emit(
            {
                "status": "conflict",
                "error": str(exc),
                "scheme_version": exc.scheme_version,
                "existing_run_id": exc.existing_run_id,
                "reason": exc.reason,
            }
        )
        return 2
    except (OSError, ValueError, RuntimeError) as exc:
        _emit({"status": "error", "error": str(exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
