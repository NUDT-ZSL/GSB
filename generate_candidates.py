#!/usr/bin/env python3
"""Generate a deterministic synthetic plankton candidate batch."""

from __future__ import annotations

import argparse
import sys

from plankton_nms.cli_utils import (
    add_config_arguments,
    config_from_args,
    emit_config_error,
    emit_json,
    write_candidate_bundle,
)
from plankton_nms.config import ConfigError
from plankton_nms.synthesis import synthesize_candidates


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_config_arguments(parser)
    parser.add_argument(
        "--views",
        type=int,
        default=32,
        help="Number of synthetic microscope views (default: 32).",
    )
    parser.add_argument(
        "--noise-per-view",
        type=int,
        default=3,
        help="Low-confidence noise candidates per view (default: 3).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Candidate NPZ destination. Defaults to a seed/config-specific path.",
    )
    parser.add_argument(
        "--metadata-output",
        default=None,
        help="Truth/configuration JSON sidecar destination.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = config_from_args(args)
    except ConfigError as error:
        return emit_config_error(error)

    if args.views <= 0:
        return emit_config_error(
            ConfigError("views", "Configuration item \"views\" must be a positive integer.")
        )
    if args.noise_per_view < 0:
        return emit_config_error(
            ConfigError(
                "noise_per_view",
                'Configuration item "noise_per_view" must be >= 0.',
            )
        )

    output = args.output or (
        f"data/candidates_seed{config.seed}_"
        f"iou{config.iou_threshold:.6g}_conf{config.confidence_min:.6g}.npz"
    )
    try:
        batch = synthesize_candidates(
            config.seed,
            config.iou_threshold,
            config.confidence_min,
            views=args.views,
            noise_per_view=args.noise_per_view,
        )
        output_path, metadata_path = write_candidate_bundle(
            output,
            args.metadata_output,
            batch,
            views=args.views,
        )
    except ConfigError as error:
        return emit_config_error(error)

    payload = {
        "code": "OK",
        "config": config.as_dict(),
        "output": str(output_path),
        "metadata_output": str(metadata_path),
        "candidate_count": batch.candidate_count,
        "category_count": batch.category_count,
        "views": args.views,
        "truth_count_by_category": {
            str(k): v for k, v in batch.truth_count_by_category().items()
        },
        "truth_ids": {
            str(k): list(v) for k, v in sorted(batch.truth_ids.items())
        },
    }
    emit_json(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
