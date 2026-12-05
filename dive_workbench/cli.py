"""Command-line operations for build, report, render, revision and acceptance."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from .constants import DATA_DIR, DEFAULT_SEED, PROJECTS_DIR
from .generator import generate_samples
from .pipeline import (
    build_project,
    load_project,
    project_name_for_seed,
    project_summary,
    render_saved_segment,
)
from .revision import revise_camera
from .utils import read_json


def _default_project_path(seed: int) -> Path:
    return PROJECTS_DIR / project_name_for_seed(seed) / "project.json"


def _build(args: argparse.Namespace) -> int:
    project_dir = (
        Path(args.project).resolve()
        if args.project
        else PROJECTS_DIR / project_name_for_seed(args.seed)
    )
    project = build_project(
        seed=args.seed,
        data_root=Path(args.data).resolve(),
        project_dir=project_dir,
        render=not args.no_render,
    )
    print(json.dumps(project_summary(project), ensure_ascii=False, indent=2))
    print(f"\nproject: {project_dir / 'project.json'}")
    return 0


def _report(args: argparse.Namespace) -> int:
    project = load_project(Path(args.project))
    print(json.dumps(project_summary(project), ensure_ascii=False, indent=2))
    return 0


def _render(args: argparse.Namespace) -> int:
    manifest = render_saved_segment(
        Path(args.project), args.segment, Path(args.output)
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def _revise(args: argparse.Namespace) -> int:
    request = {"camera": args.camera}
    if args.offset_s is not None:
        request["offset_s"] = args.offset_s
    if args.offset_delta_ms is not None:
        request["offset_delta_ms"] = args.offset_delta_ms
    if args.drift_ppm is not None:
        request["drift_ppm"] = args.drift_ppm
    if args.drift_ppm_delta is not None:
        request["drift_ppm_delta"] = args.drift_ppm_delta
    report = revise_camera(
        Path(args.project),
        request,
        data_root=Path(args.data).resolve(),
        verify_full_recompute=not args.no_verify,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["consistency"]["consistent"] else 1


def _verify(args: argparse.Namespace) -> int:
    project_path = Path(args.project).resolve()
    data_root = Path(args.data).resolve()
    project = load_project(project_path)
    truth = read_json(data_root / "truth.json")
    checks: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: Any) -> None:
        checks.append({"name": name, "passes": bool(condition), "detail": detail})

    offset_tolerance_ms = float(args.offset_tolerance_ms)
    drift_tolerance_ppm = float(args.drift_tolerance_ppm)
    boundary_tolerance_ms = float(args.boundary_tolerance_ms)
    sync_tolerance_ms = float(args.sync_tolerance_ms)

    for camera in ("poolside", "handheld", "wide"):
        estimated = project["estimates"]["cameras"][camera]
        expected = truth["camera_models"][camera]
        offset_error_ms = abs(estimated["offset_s"] - expected["start_offset_s"]) * 1e3
        drift_error_ppm = abs(estimated["drift_ppm"] - expected["drift_ppm"])
        check(
            f"camera_offset::{camera}",
            offset_error_ms <= offset_tolerance_ms,
            {"error_ms": offset_error_ms, "tolerance_ms": offset_tolerance_ms},
        )
        check(
            f"camera_drift::{camera}",
            drift_error_ppm <= drift_tolerance_ppm,
            {"error_ppm": drift_error_ppm, "tolerance_ppm": drift_tolerance_ppm},
        )

    pair_truth = {pair["pair_id"]: pair for pair in truth["pair_truth"]}
    for pair in project["estimates"]["pairs"]:
        expected = pair_truth[pair["pair_id"]]
        drift_error = abs(
            pair["applied"]["drift_ppm"] - expected["drift_ppm"]
        )
        intercept_error_ms = (
            abs(
                pair["applied"]["local_b_intercept_s"]
                - expected["local_b_intercept_s"]
            )
            * 1e3
        )
        check(
            f"pair_drift::{pair['pair_id']}",
            drift_error <= drift_tolerance_ppm,
            {"error_ppm": drift_error, "tolerance_ppm": drift_tolerance_ppm},
        )
        check(
            f"pair_offset::{pair['pair_id']}",
            intercept_error_ms <= offset_tolerance_ms,
            {"error_ms": intercept_error_ms, "tolerance_ms": offset_tolerance_ms},
        )
        confidence = pair["main_peak_confidence"]["camera_a_min"]
        check(
            f"pairing_confidence::{pair['pair_id']}",
            confidence is not None and confidence >= 0.15,
            {"minimum_peak_confidence": confidence},
        )

    truth_segments = {segment["id"]: segment for segment in truth["segments"]}
    for segment in project["segments"]:
        expected = truth_segments[segment["id"]]
        start_error_ms = (
            abs(segment["unified"]["start_s"] - expected["start_global_s"]) * 1e3
        )
        end_error_ms = (
            abs(segment["unified"]["end_s"] - expected["end_global_s"]) * 1e3
        )
        check(
            f"segment_boundary::{segment['id']}",
            max(start_error_ms, end_error_ms) <= boundary_tolerance_ms,
            {"start_error_ms": start_error_ms, "end_error_ms": end_error_ms},
        )
        expected_sync_ms = (
            expected["gesture_global_s"] - expected["cue_global_s"]
        ) * 1e3
        sync_error_ms = abs(segment["sync"]["error_ms"] - expected_sync_ms)
        check(
            f"sync_truth::{segment['id']}",
            sync_error_ms <= sync_tolerance_ms,
            {"error_ms": sync_error_ms, "tolerance_ms": sync_tolerance_ms},
        )
        check(
            f"subtitle_zero_overlap::{segment['id']}",
            segment["layout"]["mask_metrics"]["overlap_pixels_max"] == 0,
            {
                "overlap_pixels_max": segment["layout"]["mask_metrics"][
                    "overlap_pixels_max"
                ],
                "coverage_ratio_max": segment["layout"]["mask_metrics"][
                    "coverage_ratio_max"
                ],
            },
        )
        check(
            f"pip_inset::{segment['id']}",
            min(segment["layout"]["constraints"]["pip_main_inset_px"].values())
            >= segment["layout"]["constraints"]["pip_main_min_inset_px"],
            segment["layout"]["constraints"],
        )

    for camera, audio in project["aligned_audio"].items():
        validation = audio["pulse_validation"]
        check(
            f"aligned_pulse_position::{camera}",
            validation["matched_events"] == validation["total_events"]
            and validation["max_abs_error_ms"] is not None
            and validation["max_abs_error_ms"] <= 2.0,
            validation,
        )

    with tempfile.TemporaryDirectory(prefix="dive-render-check-") as temp_dir:
        for segment in project["segments"]:
            output = Path(temp_dir) / segment["id"]
            manifest = render_saved_segment(project_path, segment["id"], output)
            expected_hashes = [
                frame["sha256"] for frame in segment["render"]["frames"]
            ]
            actual_hashes = [frame["sha256"] for frame in manifest["frames"]]
            check(
                f"offline_render_identical::{segment['id']}",
                expected_hashes == actual_hashes,
                {
                    "expected_frames": len(expected_hashes),
                    "actual_frames": len(actual_hashes),
                },
            )

    revision = project.get("incremental_revision")
    if revision:
        check(
            "incremental_revision_consistent",
            revision["consistency"]["consistent"],
            revision["consistency"],
        )
    else:
        check(
            "incremental_revision_consistent",
            True,
            {"detail": "no revision recorded in this project"},
        )

    passed = all(item["passes"] for item in checks)
    result = {
        "project": str(project_path),
        "seed": project["seed"],
        "checks": checks,
        "passed": passed,
        "failed_checks": [item["name"] for item in checks if not item["passes"]],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def _determinism(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="dive-determinism-") as temp_dir:
        paths = []
        for index in range(2):
            output = Path(temp_dir) / f"run{index}"
            generate_samples(args.seed, output, overwrite=True)
            checksum_document = read_json(output / "checksums.json")
            paths.append(checksum_document["files"])
        identical = paths[0] == paths[1]
        print(
            json.dumps(
                {
                    "seed": args.seed,
                    "file_count": len(paths[0]),
                    "byte_identical_checksums": identical,
                    "passed": identical,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if identical else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="build project from generated sources")
    build.add_argument("--seed", type=int, default=DEFAULT_SEED)
    build.add_argument("--data", type=Path, default=DATA_DIR)
    build.add_argument("--project", type=Path)
    build.add_argument("--no-render", action="store_true")
    build.set_defaults(func=_build)

    report = subparsers.add_parser("report", help="print project summary")
    report.add_argument(
        "--project", type=Path, default=_default_project_path(DEFAULT_SEED)
    )
    report.set_defaults(func=_report)

    render = subparsers.add_parser("render", help="offline render one segment")
    render.add_argument(
        "--project", type=Path, default=_default_project_path(DEFAULT_SEED)
    )
    render.add_argument("--segment", required=True)
    render.add_argument("--output", type=Path, required=True)
    render.set_defaults(func=_render)

    revise = subparsers.add_parser("revise", help="revise one camera clock")
    revise.add_argument(
        "--project", type=Path, default=_default_project_path(DEFAULT_SEED)
    )
    revise.add_argument("--data", type=Path, default=DATA_DIR)
    revise.add_argument("--camera", required=True, choices=["poolside", "handheld", "wide"])
    revise.add_argument("--offset-s", type=float)
    revise.add_argument("--offset-delta-ms", type=float)
    revise.add_argument("--drift-ppm", type=float)
    revise.add_argument("--drift-ppm-delta", type=float)
    revise.add_argument("--no-verify", action="store_true")
    revise.set_defaults(func=_revise)

    verify = subparsers.add_parser("verify", help="run acceptance checks")
    verify.add_argument(
        "--project", type=Path, default=_default_project_path(DEFAULT_SEED)
    )
    verify.add_argument("--data", type=Path, default=DATA_DIR)
    verify.add_argument("--offset-tolerance-ms", type=float, default=2.0)
    verify.add_argument("--drift-tolerance-ppm", type=float, default=5.0)
    verify.add_argument("--boundary-tolerance-ms", type=float, default=2.0)
    verify.add_argument("--sync-tolerance-ms", type=float, default=50.0)
    verify.set_defaults(func=_verify)

    determinism = subparsers.add_parser(
        "determinism", help="generate twice and compare byte checksums"
    )
    determinism.add_argument("--seed", type=int, default=DEFAULT_SEED)
    determinism.set_defaults(func=_determinism)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
