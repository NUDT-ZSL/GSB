"""Command-line entry point for fusion acceptance reports."""

from __future__ import annotations

import argparse
import json
import sys

from .data import generate_samples, load_layer
from .errors import BusinessError
from .pipeline import analyze_layer
from .reporting import (
    build_reports,
    config_id,
    configuration_identity,
    existing_reports,
    store_reports,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/generated")
    parser.add_argument("--reports-dir", default="reports")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="regenerate fixed-seed samples even if a manifest exists",
    )
    parser.add_argument("--warmup-runs", type=int, default=2)
    parser.add_argument("--repeat-runs", type=int, default=7)
    parser.add_argument(
        "--json",
        action="store_true",
        help="print a compact machine-readable summary",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        manifest = generate_samples(
            args.data_dir, seed=args.seed, force=args.regenerate
        )
        precision_modes = list(manifest["precision_modes"])
        configuration = configuration_identity(
            manifest,
            precision_modes,
            warmup_runs=args.warmup_runs,
            repeat_runs=args.repeat_runs,
        )
        current_config_id = config_id(configuration)
        cached = existing_reports(args.reports_dir, current_config_id)
        if cached is not None:
            for entry in manifest["layers"]:
                load_layer(args.data_dir, entry)
            result = {
                "config_id": current_config_id,
                "reports": cached,
                "status": "reused_identical_reports",
            }
            print(
                json.dumps(result, ensure_ascii=False, sort_keys=True)
                if args.json
                else (
                    f"reused immutable reports for {current_config_id}\n"
                    + "\n".join(
                        f"  {name}: {path}"
                        for name, path in sorted(cached.items())
                    )
                )
            )
            return 0

        analyses = []
        for entry in manifest["layers"]:
            arrays = load_layer(args.data_dir, entry)
            for precision in precision_modes:
                analyses.append(
                    analyze_layer(
                        entry,
                        arrays,
                        precision,
                        warmup_runs=args.warmup_runs,
                        repeat_runs=args.repeat_runs,
                    )
                )

        reports = build_reports(
            analyses,
            manifest,
            configuration,
            current_config_id,
            precision_modes,
        )
        paths = store_reports(args.reports_dir, current_config_id, reports)
        error_summary = reports["error_report.json"]["summary"]
        classification_summary = reports["classification.json"]["summary"]
        result = {
            "config_id": current_config_id,
            "reports": paths,
            "status": "generated",
            "summary": {
                "all_layer_numerics_passed": error_summary[
                    "all_layer_numerics_passed"
                ],
                "all_precisions_releasable": classification_summary[
                    "all_precisions_releasable"
                ],
                "memory_saved_overall_bytes": error_summary[
                    "memory_saved_overall_bytes"
                ],
                "memory_saved_overall_percent": error_summary[
                    "memory_saved_overall_percent"
                ],
                "precision_releases": {
                    precision: item["releasable"]
                    for precision, item in classification_summary[
                        "by_precision"
                    ].items()
                },
            },
        }
        print(
            json.dumps(result, ensure_ascii=False, sort_keys=True)
            if args.json
            else (
                f"generated reports for {current_config_id}\n"
                + "\n".join(
                    f"  {name}: {path}" for name, path in sorted(paths.items())
                )
                + f"\nnumerics passed: {error_summary['all_layer_numerics_passed']}"
                + f"\nreleasable: {classification_summary['all_precisions_releasable']}"
                + f"\nmemory saved: {error_summary['memory_saved_overall_bytes']} bytes "
                + f"({error_summary['memory_saved_overall_percent']:.2f}%)"
            )
        )
        return 0
    except BusinessError as error:
        print(
            json.dumps(error.as_dict(), ensure_ascii=False, sort_keys=True),
            file=sys.stderr,
        )
        return 2
