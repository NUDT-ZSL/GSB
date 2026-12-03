"""Command-line interface for the offline morphology pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .config import load_config
from .pipeline import get_history, run_pipeline, verify_pipeline
from .sample_generator import generate_all_samples


def _json_print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        default="config/default.json",
        help="local JSON configuration file",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="repository root used to resolve relative paths",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leafmorph",
        description="Offline deterministic leaf morphology drawing and verification",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    samples = subparsers.add_parser(
        "generate-samples",
        help="generate fixed-seed scan images and ground-truth files",
    )
    _add_common(samples)
    samples.add_argument("--species", help="generate only one species_id")

    run = subparsers.add_parser(
        "run",
        help="extract structures, align terms, draw line art and write reports",
    )
    _add_common(run)
    run.add_argument("--task-id", help="override the configured task_id")
    run.add_argument("--species", action="append", help="species_id; repeatable")
    run.add_argument(
        "--force",
        action="store_true",
        help="replace an existing same-version bundle with different bytes",
    )

    verify = subparsers.add_parser(
        "verify",
        help="check truth alignment, out-of-range review routing and exact reruns",
    )
    _add_common(verify)
    verify.add_argument("--task-id", help="override the configured task_id")

    history = subparsers.add_parser(
        "history",
        help="show locally persisted versions for a species and task",
    )
    _add_common(history)
    history.add_argument("--task-id", help="override the configured task_id")
    history.add_argument("--species", required=True, help="species_id")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate-samples":
            config = load_config(args.config)
            generated = generate_all_samples(
                config,
                Path(args.root).resolve(),
                only_species=args.species,
            )
            _json_print(
                {
                    "task_id": config["task_id"],
                    "generated": [
                        {
                            "species_id": item["manifest"]["species_id"],
                            "sample_version": item["sample_version"],
                            "scan": str(item["scan_path"]),
                            "ground_truth": str(item["ground_truth_path"]),
                        }
                        for item in generated
                    ],
                }
            )
            return 0
        if args.command == "run":
            run_result = run_pipeline(
                args.config,
                args.root,
                task_id=args.task_id,
                species_ids=args.species,
                force=args.force,
            )
            _json_print(
                {
                    "task_id": run_result["task_id"],
                    "species_count": run_result["species_count"],
                    "results": [
                        {
                            "species_id": result["species_id"],
                            "input_version": result["input_version"],
                            "sample_version": result["sample_version"],
                            "output_dir": str(result["output_dir"]),
                            "status": result["manifest"]["status"],
                            "review_count": result["manifest"]["review_count"],
                            "review_organ_ids": result["manifest"]["review_organ_ids"],
                            "truth_check_passed": result["truth_check"]["passed"],
                            "lineart_generation_digest": result["lineart"][
                                "pointwise_digest"
                            ],
                        }
                        for result in run_result["results"]
                    ],
                }
            )
            return 0
        if args.command == "verify":
            result = verify_pipeline(
                args.config,
                args.root,
                task_id=args.task_id,
            )
            _json_print(result)
            return 0 if result["all_passed"] else 1
        if args.command == "history":
            _json_print(
                get_history(
                    args.config,
                    args.root,
                    task_id=args.task_id,
                    species_id=args.species,
                )
            )
            return 0
    except Exception as error:  # CLI reports actionable local errors.
        print(f"leafmorph: error: {error}", file=sys.stderr)
        return 2
    parser.error("unknown command")
    return 2
