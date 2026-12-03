"""CLI entry point: ``python -m rope_extrapolation``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .corpus import DOMAINS
from .errors import RopeError
from .experiment import ExperimentSettings, run_experiment


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a deterministic segmented-RoPE extrapolation study and write "
            "rotation-angle, frequency-base, loss, PPL, and recommendation "
            "evidence."
        )
    )
    parser.add_argument("--output-dir", type=Path, default=Path("results"))
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--original-train-length", type=int, default=128)
    parser.add_argument("--target-context-length", type=int, default=512)
    parser.add_argument("--scaling-factor", type=float, default=2.0)
    parser.add_argument("--head-dim", type=int, default=16)
    parser.add_argument("--channel-group-size", type=int, default=2)
    parser.add_argument("--protected-group-count", type=int, default=4)
    parser.add_argument("--base", type=float, default=10000.0)
    parser.add_argument(
        "--scaling-strategy",
        choices=("dynamic_ntk", "scale_only", "linear_context"),
        default="dynamic_ntk",
    )
    parser.add_argument("--n-layers", type=int, default=2)
    parser.add_argument("--n-heads", type=int, default=4)
    parser.add_argument("--mlp-dim", type=int, default=128)
    parser.add_argument("--model-seed", type=int, default=20261204)
    parser.add_argument("--base-steps", type=int, default=24)
    parser.add_argument("--extended-steps", type=int, default=48)
    parser.add_argument("--learning-rate", type=float, default=2e-3)
    parser.add_argument("--batch-order-seed", type=int, default=20261204)
    parser.add_argument("--increase-threshold", type=float, default=0.05)
    parser.add_argument("--minimum-long-improvement", type=float, default=0.01)
    parser.add_argument("--train-samples-per-domain", type=int, default=1)
    parser.add_argument("--validation-samples-per-domain", type=int, default=2)
    parser.add_argument("--block-size", type=int, default=16)
    parser.add_argument("--head-chunk-size", type=int, default=4)
    parser.add_argument("--block-tolerance", type=float, default=1e-6)
    parser.add_argument(
        "--short-ppl-tolerance",
        type=float,
        default=1e-3,
        help="allowed relative short-context perplexity increase (default: 0.1%%)",
    )
    parser.add_argument("--domains", nargs="+", choices=DOMAINS, default=list(DOMAINS))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    namespace = parser.parse_args(argv)
    try:
        settings = ExperimentSettings(
            **{
                key: value
                for key, value in vars(namespace).items()
                if key != "domains"
            },
            domains=tuple(namespace.domains),
        )
        acceptance = run_experiment(settings)
    except RopeError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False), file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "output_dir": str(namespace.output_dir),
                "short_angle_exact": acceptance[
                    "short_position_angles_bit_exact"
                ],
                "reference_check": acceptance["independent_reference_check"][
                    "ok"
                ],
                "block_invariance": acceptance["block_invariance"]["ok"],
                "recommendation": acceptance["recommendation"].get(
                    "recommended"
                ),
                "short_preservation_ok": acceptance["short_preservation"].get(
                    "ok"
                ),
                "all_core_checks_pass": acceptance["all_core_checks_pass"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
