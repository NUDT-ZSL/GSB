"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import InputError, load_manifest
from .generator import dump_json, generate_project
from .pipeline import build_report


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "project.json"
DEFAULT_MANIFEST = PROJECT_ROOT / "samples" / "manifest.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claim-skew",
        description=(
            "Deterministic local claim-document skew detection and "
            "two-stage aggregation lab."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("run", "generate", "check"),
        default="run",
        help="run the full report, regenerate samples, or compact-check acceptance",
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="project configuration JSON path",
    )
    parser.add_argument(
        "--manifest",
        default=str(DEFAULT_MANIFEST),
        help="sample manifest JSON path",
    )
    parser.add_argument(
        "--output",
        help="also write the deterministic report to this path",
    )
    parser.add_argument(
        "--force-config",
        action="store_true",
        help="with generate, overwrite the configuration from the built-in default",
    )
    return parser


def _write_output(text: str, output_path: str | None) -> None:
    if output_path:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            config, _ = generate_project(
                args.config,
                args.manifest,
                force_config=args.force_config,
            )
            summary = {
                "status": "generated",
                "config": str(Path(args.config)),
                "manifest": str(Path(args.manifest)),
                "seed": config.get("seed"),
            }
            sys.stdout.write(dump_json(summary))
            return 0

        from .config import read_json

        config = read_json(args.config)
        manifest = load_manifest(args.manifest)
        report = build_report(config, manifest)
        text = dump_json(report)
        if args.command == "check":
            compact = {
                "acceptance": report["acceptance"],
                "skew": {
                    "heavy_keys": report["skew_assessment"]["heavy_keys"],
                    "max_record_count_to_mean_ratio": report[
                        "skew_assessment"
                    ]["max_record_count_to_mean_ratio"],
                },
                "balance": report["balance_comparison"],
                "incremental": {
                    "append": {
                        "merge_matches_full_recompute": report[
                            "incremental_runs"
                        ]["append"]["merge_matches_full_recompute"],
                        "affected_partitions": report["incremental_runs"][
                            "append"
                        ]["affected_partitions"],
                    },
                    "routing_adjustment": {
                        "merge_matches_full_recompute": report[
                            "incremental_runs"
                        ]["routing_adjustment"][
                            "merge_matches_full_recompute"
                        ],
                        "affected_partitions": report["incremental_runs"][
                            "routing_adjustment"
                        ]["affected_partitions"],
                    },
                },
            }
            text = dump_json(compact)
        _write_output(text, args.output)
        sys.stdout.write(text)
        if args.command == "run" and not report["acceptance"]["passed"]:
            return 1
        if args.command == "check" and not report["acceptance"]["passed"]:
            return 1
        return 0
    except (InputError, ValueError) as exc:
        sys.stdout.write(
            dump_json(
                {
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                }
            )
        )
        return 2
    except json.JSONDecodeError as exc:
        sys.stdout.write(
            dump_json(
                {
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                }
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
