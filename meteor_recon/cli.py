"""CLI for generation, analysis, acceptance runs, inspection and recomputation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from .acceptance import run_acceptance
from .generator import generate_from_file
from .jsonio import read_json, write_json
from .pipeline import analyze_sample, load_sample
from .triangulate import compare_triangulation, independent_triangulate_point


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))


def _cmd_generate(args: argparse.Namespace) -> int:
    missing: dict[str, list[list[int]]] = {}
    for specification in args.inject_missing or []:
        try:
            station_id, start, stop = specification.split(":")
            missing.setdefault(station_id, []).append([int(start), int(stop)])
        except ValueError as error:
            raise SystemExit(
                f"invalid --inject-missing {specification!r}; "
                "expected STATION:START:STOP"
            ) from error
    offsets: dict[str, float] = {}
    for specification in args.set_time_offset_ms or []:
        try:
            station_id, milliseconds = specification.split(":")
            offsets[station_id] = float(milliseconds)
        except ValueError as error:
            raise SystemExit(
                f"invalid --set-time-offset-ms {specification!r}; "
                "expected STATION:MILLISECONDS"
            ) from error
    out = generate_from_file(
        args.config,
        args.output,
        seed=args.seed,
        overwrite=args.overwrite,
        injection_missing=missing or None,
        timestamp_offsets_ms=offsets or None,
    )
    _print_json(
        {
            "generated": str(out),
            "manifest": str(out / "manifest.json"),
            "checksums": str(out / "checksums.json"),
        }
    )
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    analysis = analyze_sample(
        args.sample,
        args.output,
        overwrite=args.overwrite,
        threshold_sigma=args.threshold_sigma,
        min_parallax_deg=args.min_parallax_deg,
        max_reprojection_error_px=args.max_reprojection_error_px,
        independent_tolerance_m=args.independent_tolerance_m,
        position_rms_limit_m=args.position_rms_limit_m,
        position_max_limit_m=args.position_max_limit_m,
        direction_limit_deg=args.direction_limit_deg,
    )
    _print_json(analysis["summary"] | {"pair_ids": analysis["pair_ids"]})
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    report = run_acceptance(
        args.output,
        config_path=args.config,
        seed=args.seed,
        overwrite=args.overwrite,
        position_rms_limit_m=args.position_rms_limit_m,
        position_max_limit_m=args.position_max_limit_m,
        direction_limit_deg=args.direction_limit_deg,
        independent_tolerance_m=args.independent_tolerance_m,
    )
    _print_json(
        {
            "passed": report["passed"],
            "checks": report["checks"],
            "pair_count": report["pair_count"],
            "pair_validation_summary": report["pair_validation_summary"],
            "report": str(Path(args.output) / "acceptance_report.json"),
            "results": str(Path(args.output) / "results"),
        }
    )
    return 0 if report["passed"] else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    results = Path(args.results)
    if args.pair:
        payload = read_json(results / "pairs" / f"{args.pair}.json")
    else:
        payload = read_json(results / "analysis.json")
    _print_json(payload)
    return 0


def _cmd_recompute(args: argparse.Namespace) -> int:
    sample = load_sample(args.sample)
    results = Path(args.results)
    pair_ids = (
        [args.pair]
        if args.pair
        else read_json(results / "analysis.json")["pair_ids"]
    )
    output: dict[str, Any] = {
        "schema_version": "1.0",
        "implementation": (
            "SciPy nonlinear pixel-reprojection minimization initialized by "
            "linear DLT; independent of primary closest-ray triangulation"
        ),
        "tolerance_m": float(args.tolerance_m),
        "pairs": [],
    }
    station_a_id, station_b_id = sample["station_ids"]
    all_passed = True
    for pair_id in pair_ids:
        pair = read_json(results / "pairs" / f"{pair_id}.json")
        camera_a = sample["cameras"][station_a_id]
        camera_b = sample["cameras"][station_b_id]
        points = []
        for point in pair["triangulation_points"]:
            uv_a = np.asarray(point["pixel_uv_station_A"], dtype=float)
            uv_b = np.asarray(point["pixel_uv_station_B"], dtype=float)
            independent = independent_triangulate_point(
                uv_a=uv_a,
                uv_b=uv_b,
                camera_a=camera_a,
                camera_b=camera_b,
            )
            comparison = compare_triangulation(
                point["position_enu_m"],
                independent["point_enu_m"],
                tolerance_m=args.tolerance_m,
            )
            passed = bool(comparison["passed"] and point["accepted"])
            all_passed = all_passed and passed
            points.append(
                {
                    "point_id": point["point_id"],
                    "primary_accepted": point["accepted"],
                    "primary_position_enu_m": point["position_enu_m"],
                    "independent_position_enu_m": independent["point_enu_m"],
                    "difference_m": comparison["difference_m"],
                    "passed": passed,
                    "solver": independent,
                }
            )
        maximum = max(
            (point["difference_m"] for point in points if point["primary_accepted"]),
            default=None,
        )
        output["pairs"].append(
            {
                "pair_id": pair_id,
                "points_checked": sum(1 for point in points if point["primary_accepted"]),
                "max_difference_m": maximum,
                "passed": all(point["passed"] for point in points if point["primary_accepted"]),
                "points": points,
            }
        )
    output["all_pairs_passed"] = all_passed
    if args.output:
        write_json(Path(args.output), output)
    _print_json(
        {
            "all_pairs_passed": all_passed,
            "pairs": [
                {
                    key: pair[key]
                    for key in (
                        "pair_id",
                        "points_checked",
                        "max_difference_m",
                        "passed",
                    )
                }
                for pair in output["pairs"]
            ],
        }
    )
    return 0 if all_passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meteor_recon",
        description=(
            "Deterministic two-station meteor detection, association, "
            "triangulation, truth validation and independent recomputation."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="render deterministic samples")
    generate.add_argument("--output", required=True)
    generate.add_argument("--config", default=None)
    generate.add_argument("--seed", type=int, default=None)
    generate.add_argument("--overwrite", action="store_true")
    generate.add_argument(
        "--inject-missing",
        action="append",
        metavar="STATION:START:STOP",
        help="replace a station's missing-frame ranges (STOP is exclusive)",
    )
    generate.add_argument(
        "--set-time-offset-ms",
        action="append",
        metavar="STATION:MILLISECONDS",
        help="override a station's timestamp tag offset",
    )
    generate.set_defaults(handler=_cmd_generate)

    analyze = subparsers.add_parser("analyze", help="run the full analysis pipeline")
    analyze.add_argument("--sample", required=True)
    analyze.add_argument("--output", required=True)
    analyze.add_argument("--overwrite", action="store_true")
    analyze.add_argument("--threshold-sigma", type=float, default=5.0)
    analyze.add_argument("--min-parallax-deg", type=float, default=0.35)
    analyze.add_argument("--max-reprojection-error-px", type=float, default=4.0)
    analyze.add_argument("--independent-tolerance-m", type=float, default=1.0)
    analyze.add_argument("--position-rms-limit-m", type=float, default=50.0)
    analyze.add_argument("--position-max-limit-m", type=float, default=120.0)
    analyze.add_argument("--direction-limit-deg", type=float, default=0.5)
    analyze.set_defaults(handler=_cmd_analyze)

    validate = subparsers.add_parser(
        "validate", help="run deterministic, truth and independent acceptance checks"
    )
    validate.add_argument("--output", required=True)
    validate.add_argument("--config", default=None)
    validate.add_argument("--seed", type=int, default=None)
    validate.add_argument("--overwrite", action="store_true")
    validate.add_argument("--independent-tolerance-m", type=float, default=1.0)
    validate.add_argument("--position-rms-limit-m", type=float, default=50.0)
    validate.add_argument("--position-max-limit-m", type=float, default=120.0)
    validate.add_argument("--direction-limit-deg", type=float, default=0.5)
    validate.set_defaults(handler=_cmd_validate)

    inspect = subparsers.add_parser(
        "inspect", help="print analysis or one pair artifact"
    )
    inspect.add_argument("--results", required=True)
    inspect.add_argument("--pair", default=None)
    inspect.set_defaults(handler=_cmd_inspect)

    recompute = subparsers.add_parser(
        "recompute", help="independently recompute persisted pair triangulation"
    )
    recompute.add_argument("--sample", required=True)
    recompute.add_argument("--results", required=True)
    recompute.add_argument("--pair", default=None)
    recompute.add_argument("--tolerance-m", type=float, default=1.0)
    recompute.add_argument("--output", default=None)
    recompute.set_defaults(handler=_cmd_recompute)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))
