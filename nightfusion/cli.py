from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from .config import ProcessingConfig
from .evaluate import evaluate_run
from .generator import append_frame, describe_dataset, generate_dataset
from .io_utils import load_json, load_manifest, save_json
from .pipeline import (
    compare_incremental_with_full,
    compute_run,
    load_run_for_diagnostics,
    write_run,
)


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _build_config(args: argparse.Namespace) -> ProcessingConfig:
    config = ProcessingConfig.from_file(getattr(args, "config", None))
    config.apply_overrides(getattr(args, "set", None))
    return config


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.append:
        if args.extra_frames != 1:
            raise ValueError("--append currently adds exactly one frame per invocation")
        manifest = append_frame(args.out)
    else:
        manifest = generate_dataset(
            args.out,
            seed=args.seed,
            frame_count=args.frames,
            width=args.width,
            height=args.height,
            block_size=args.block_size,
        )
    print(describe_dataset(manifest))
    print(f"manifest: {Path(args.out).resolve() / 'manifest.json'}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    config = _build_config(args)
    previous_dir = args.incremental_from
    if args.incremental and not previous_dir:
        default_previous = Path(args.output).parent / (Path(args.output).name + "_previous")
        if not default_previous.exists():
            raise ValueError(
                "--incremental requires --incremental-from pointing to an earlier run directory"
            )
        previous_dir = str(default_previous)
    result = compute_run(args.input, config, previous_dir=previous_dir)
    if previous_dir:
        comparison = compare_incremental_with_full(result, config)
        result.incremental["full_comparison"] = comparison
        result.summary["incremental"] = result.incremental
        previous_regions = load_json(Path(previous_dir) / "regions.json")
        previous_levels = {
            item["id"]: item["visibility_level"] for item in previous_regions["regions"]
        }
        current_regions = {
            item["id"]: item for item in result.region_result["regions"]
        }
        changes = []
        improved = []
        level_rank = {"unidentifiable": 0, "critical": 1, "identifiable": 2}
        for region_id, previous_level in previous_levels.items():
            current = current_regions.get(region_id)
            if current is None:
                continue
            previous_item = next(
                (item for item in previous_regions["regions"] if item["id"] == region_id), {}
            )
            if previous_item.get("is_dark"):
                delta_level = level_rank[current["visibility_level"]] - level_rank.get(previous_level, 0)
                delta_contrast = float(current["local_contrast"] - previous_item.get("local_contrast", 0.0))
                delta_snr = float(current["effective_snr"] - previous_item.get("effective_snr", 0.0))
                change = {
                    "region_id": region_id,
                    "previous_level": previous_level,
                    "current_level": current["visibility_level"],
                    "level_delta": delta_level,
                    "contrast_delta": round(delta_contrast, 6),
                    "snr_delta": round(delta_snr, 6),
                }
                changes.append(change)
                if delta_level > 0 or delta_contrast > 0.001:
                    improved.append(change)
        comparison["dark_zone_changes"] = changes
        comparison["dark_zone_improved"] = improved
    summary = write_run(result, args.output)
    print(
        f"run={summary['run_id']} mode={summary['mode']} frames={summary['frame_count']} "
        f"output={Path(args.output).resolve()}"
    )
    print(
        f"suspicious={summary['registration']['suspicious_frame_ids']} "
        f"ghosts={summary['fusion']['ghost_alert_count']} "
        f"regions={summary['regions']['level_counts']}"
    )
    if previous_dir:
        comparison = result.incremental["full_comparison"]
        print(
            f"incremental diff_pixels={comparison['diff_pixels']} "
            f"primary_region={comparison['primary_difference_region']} "
            f"levels_match={comparison['levels_match']}"
        )
    return 0


def _cmd_incremental(args: argparse.Namespace) -> int:
    args.incremental = True
    args.incremental_from = args.previous
    return _cmd_run(args)


def _cmd_diagnose(args: argparse.Namespace) -> int:
    diagnostics = load_run_for_diagnostics(args.run)
    if args.region:
        matching = [item for item in diagnostics["regions"] if item["region_id"] == args.region]
        if not matching:
            raise KeyError(f"Unknown region: {args.region}")
        region = matching[0]
        frame_weights = {
            frame["frame_id"]: {
                "region_weight_share": region["frame_weight_share"].get(frame["frame_id"], 0.0),
                "global_weight_share": frame["weight_share"],
                "overlap_residual": frame["overlap_residual"],
                "inlier_count": frame["inlier_count"],
                "registration_suspicious": frame["registration_suspicious"],
            }
            for frame in diagnostics["frames"]
        }
        _print_json({"region": region, "frame_weights": frame_weights})
    else:
        _print_json(diagnostics)
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    evaluation = evaluate_run(args.dataset, args.run)
    _print_json(evaluation)
    return 0 if evaluation["pass"] else 1


def _cmd_list_regions(args: argparse.Namespace) -> int:
    diagnostics = load_run_for_diagnostics(args.run)
    _print_json(
        [
            {
                "region_id": item["region_id"],
                "visibility_level": item["visibility_level"],
                "conclusion": item["conclusion"],
                "bbox": item["bbox"],
            }
            for item in diagnostics["regions"]
        ]
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nightfusion",
        description="Deterministic nighttime multi-frame registration and fusion",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate a deterministic sample sequence")
    generate.add_argument("--out", required=True, help="Sample directory")
    generate.add_argument("--seed", type=int, default=1042, help="Fixed integer seed")
    generate.add_argument("--frames", type=int, default=7, help="Number of frames")
    generate.add_argument("--width", type=int, default=640)
    generate.add_argument("--height", type=int, default=480)
    generate.add_argument("--block-size", type=int, default=80)
    generate.add_argument("--append", action="store_true", help="Append one deterministic frame")
    generate.add_argument("--extra-frames", type=int, default=1)
    generate.set_defaults(func=_cmd_generate)

    run = subparsers.add_parser("run", help="Run registration, residual rejection, and fusion")
    run.add_argument("--input", required=True, help="Sample directory")
    run.add_argument("--output", required=True, help="Output run directory")
    run.add_argument("--config", help="JSON processing configuration")
    run.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    run.add_argument("--incremental", action="store_true", help="Enable incremental mode")
    run.add_argument("--incremental-from", help="Previous run directory")
    run.set_defaults(func=_cmd_run)

    incremental = subparsers.add_parser("incremental", help="Add/recompute only affected frames and regions")
    incremental.add_argument("--input", required=True, help="Sample directory")
    incremental.add_argument("--previous", required=True, help="Previous run directory")
    incremental.add_argument("--output", required=True, help="New output run directory")
    incremental.add_argument("--config", help="JSON processing configuration")
    incremental.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    incremental.set_defaults(func=_cmd_incremental)

    evaluate = subparsers.add_parser("evaluate", help="Check truth homographies, weights, ghosts, regions")
    evaluate.add_argument("--dataset", required=True)
    evaluate.add_argument("--run", required=True)
    evaluate.set_defaults(func=_cmd_evaluate)

    diagnose = subparsers.add_parser("diagnose", help="Print frame and region diagnostics")
    diagnose.add_argument("--run", required=True)
    diagnose.add_argument("--region", help="Optional region id, e.g. R0406")
    diagnose.set_defaults(func=_cmd_diagnose)

    list_regions = subparsers.add_parser("list-regions", help="List region levels and conclusions")
    list_regions.add_argument("--run", required=True)
    list_regions.set_defaults(func=_cmd_list_regions)
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as error:
        print(f"nightfusion: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
