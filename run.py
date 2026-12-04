#!/usr/bin/env python3
"""Command-line entry point for the ground-support index pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from gsb.config import DEFAULT_SEED
from gsb.pipeline import (
    analyze_base_artifacts,
    generate_base_artifacts,
    load_json,
    rebuild_report,
    run_all,
    run_incremental_only,
    run_verify,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=["all", "generate", "analyze", "incremental", "verify"],
        help="pipeline stage to run (default: all)",
    )
    parser.add_argument("--out", default="artifacts", help="output directory")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="fixed generation seed")
    args = parser.parse_args()
    out_dir = Path(args.out).resolve()

    if args.command == "all":
        result = run_all(out_dir, args.seed)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if args.command == "generate":
        result = generate_base_artifacts(out_dir, args.seed, reset=True)
        print(
            json.dumps(
                {
                    "seed": result["config"]["seed"],
                    "generated_records": result["generated_records"],
                    "rejected_probes": result["rejected"],
                    "period_counts": result["period_counts"],
                    "output_dir": str(out_dir),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.command == "analyze":
        analysis = analyze_base_artifacts(out_dir)
        print(
            json.dumps(
                {
                    "period_stats_consistent": analysis["stats_document"]["consistency"]["passed"],
                    "verification_all_match": analysis["verification"]["all_match"],
                    "output_dir": str(out_dir),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.command == "incremental":
        result = run_incremental_only(out_dir)
        print(
            json.dumps(
                {
                    "batch": result["document"]["batch"]["batch_id"],
                    "affected_periods": result["document"]["recomputed_periods"],
                    "consistent": result["document"]["consistent"],
                    "first_divergence": result["document"]["first_divergence"],
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                default=str,
            )
        )
        return 0

    config = load_json(out_dir / "config.json")
    verification = run_verify(out_dir)
    print(
        json.dumps(
            {
                "seed": config["seed"],
                "verification_all_match": verification["all_match"],
                "first_difference": verification["first_difference"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
