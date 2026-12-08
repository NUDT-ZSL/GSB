from __future__ import annotations

import argparse
import json
import os
import sys

from .config import DatasetSpec
from .runner import run_full_verification


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="elevator-align",
        description=(
            "Run deterministic multi-process elevator risk-score alignment "
            "verification against a single-process full reference."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default="artifacts/elevator_verification",
        help="directory for datasets, ledgers and machine-readable reports",
    )
    parser.add_argument(
        "--profiles",
        nargs="+",
        default=["baseline", "stress"],
        choices=["baseline", "stress"],
        help="sequence profiles to verify",
    )
    parser.add_argument(
        "--world-sizes",
        nargs="+",
        type=int,
        default=[2, 4, 8],
        help="data-parallel process counts (at least three are required)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=128,
        help="canonical global observation batch size",
    )
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--device-count", type=int, default=1024)
    parser.add_argument("--samples-per-device", type=int, default=3)
    parser.add_argument("--conv-channels", type=int, default=192)
    parser.add_argument("--conv-kernel", type=int, default=15)
    parser.add_argument("--feature-chunk-size", type=int, default=512)
    parser.add_argument(
        "--threshold-quantiles",
        nargs="+",
        type=float,
        default=[0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.95],
    )
    parser.add_argument(
        "--interrupt-world-size",
        type=int,
        default=4,
        help="process count used by the interruption/recovery demonstration",
    )
    parser.add_argument(
        "--timing-repeats",
        type=int,
        default=3,
        help="number of timed repetitions; the median wall time is reported",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    spec = DatasetSpec(
        seed=args.seed,
        device_count=args.device_count,
        samples_per_device=args.samples_per_device,
        conv_channels=args.conv_channels,
        conv_kernel=args.conv_kernel,
        feature_chunk_size=args.feature_chunk_size,
    )
    try:
        result = run_full_verification(
            os.path.abspath(args.output_dir),
            profile_names=args.profiles,
            spec=spec,
            world_sizes=args.world_sizes,
            orders=["asc", "desc"],
            batch_size=args.batch_size,
            threshold_quantiles=args.threshold_quantiles,
            interrupt_world_size=args.interrupt_world_size,
            timing_repeats=args.timing_repeats,
        )
    except Exception as exc:
        print(json.dumps({"status": "error", "error": repr(exc)}, ensure_ascii=False))
        return 2

    summary = result["summary"]
    print(
        json.dumps(
            {
                "status": summary["status"],
                "passed": summary["passed"],
                "summary_path": os.path.join(
                    os.path.abspath(args.output_dir), "summary.json"
                ),
                "acceptance_path": os.path.join(
                    os.path.abspath(args.output_dir), "acceptance.md"
                ),
                "profiles": {
                    name: {
                        "status": profile["status"],
                        "runs": len(profile["runs"]),
                    }
                    for name, profile in result["profiles"].items()
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if summary["passed"] else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
