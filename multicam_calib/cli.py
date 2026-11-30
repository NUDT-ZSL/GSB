"""Command line interface for the multi-camera calibration station."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .data import BoardConfig, load_json, load_observations
from .errors import CalibrationError
from .runner import build_report, write_report
from .synthetic import generate_scene
from .verification import verify_report


def _default_thresholds_path():
    packaged = Path(__file__).resolve().parent / "default_thresholds.json"
    if packaged.exists():
        return packaged
    return Path(__file__).resolve().parent.parent / "configs" / "default_thresholds.json"


def _load_thresholds(path):
    threshold_path = Path(path) if path else _default_thresholds_path()
    document = load_json(
        threshold_path,
        "THRESHOLD_CONFIG_INVALID",
        "threshold configuration",
    )
    if not isinstance(document, dict):
        raise CalibrationError(
            "THRESHOLD_CONFIG_INVALID",
            "threshold configuration must be a JSON object",
            {"path": str(threshold_path)},
            exit_code=3,
        )
    return document


def _resolve_board_path(input_path, board_path):
    if board_path:
        return Path(board_path)
    path = Path(input_path)
    candidate = path / "board.json" if path.is_dir() else path.parent / "board.json"
    if not candidate.exists():
        raise CalibrationError(
            "BOARD_CONFIG_NOT_FOUND",
            "board configuration was not supplied and board.json was not found next to the observations",
            {"input": str(path), "expected": str(candidate)},
            exit_code=2,
        )
    return candidate


def _resolve_ground_truth_path(input_path, ground_truth_path):
    if ground_truth_path:
        return Path(ground_truth_path)
    path = Path(input_path)
    candidate = (
        path / "ground_truth.json"
        if path.is_dir()
        else path.parent / "ground_truth.json"
    )
    return candidate if candidate.exists() else None


def _print_error(error):
    print(f"ERROR {error.code}: {error.message}", file=sys.stderr)
    if error.details:
        print(json.dumps(error.details, ensure_ascii=False), file=sys.stderr)


def command_generate(args):
    result = generate_scene(
        args.output,
        seed=args.seed,
        noise_px=args.noise_px,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def command_calibrate(args):
    thresholds = _load_thresholds(args.thresholds)
    if args.camera_max_iter is not None:
        thresholds.setdefault("intrinsics", {})["max_iterations"] = int(
            args.camera_max_iter
        )
    observation_document, input_meta = load_observations(args.input)
    board_path = _resolve_board_path(args.input, args.board)
    board_document = load_json(
        board_path, "BOARD_FORMAT_INVALID", "board configuration"
    )
    board = BoardConfig(board_document, board_path)
    ground_truth_path = _resolve_ground_truth_path(
        args.input, args.ground_truth
    )
    ground_truth = None
    if ground_truth_path is not None:
        ground_truth = load_json(
            ground_truth_path,
            "GROUND_TRUTH_FORMAT_INVALID",
            "ground-truth file",
        )
        input_meta["ground_truth_path"] = str(ground_truth_path)
    report = build_report(
        observation_document,
        board,
        thresholds,
        input_meta,
        board_path,
        args.max_iter,
        args.convergence,
        args.seed,
        ground_truth,
    )
    report_path = write_report(report, args.report)
    quality = report["quality_summary"]
    active = quality.get("active_cameras", [])
    summary = {
        "report": report_path,
        "status": quality.get("status"),
        "usable_for_measurement": quality.get("usable_for_measurement"),
        "reference_camera": quality.get("reference_camera"),
        "active_cameras": active,
        "failed_cameras": quality.get("failed_cameras"),
        "board_rms_before_px": quality.get("board_reprojection_rms_before_px"),
        "board_rms_after_px": quality.get("board_reprojection_rms_after_px"),
        "accepted_tie_points": quality.get("accepted_tie_points"),
        "rejected_tie_points": quality.get("rejected_tie_points"),
        "defect_counts": quality.get("defect_counts"),
        "ground_truth_passed": report.get("ground_truth_verification", {}).get(
            "passed"
        ),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if len(active) < 2:
        code = "ALL_CAMERAS_FAILED" if len(active) == 0 else "INSUFFICIENT_CALIBRATED_CAMERAS"
        print(
            f"ERROR {code}: calibration requires at least two usable cameras",
            file=sys.stderr,
        )
        return 4
    return 0


def command_verify(args):
    try:
        result = verify_report(args.report, args.input, args.board)
    except CalibrationError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise CalibrationError(
            "REPORT_VERIFICATION_FAILED",
            f"report could not be independently verified: {exc}",
            exit_code=6,
        ) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 6


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m multicam_calib",
        description="Multi-camera planar-target calibration and quality reporting.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="Generate a deterministic synthetic multi-camera scene."
    )
    generate.add_argument("--output", required=True, help="Output directory.")
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--noise-px", type=float, default=0.05)
    generate.set_defaults(handler=command_generate)

    calibrate = subparsers.add_parser(
        "calibrate", help="Calibrate cameras and write a structured quality report."
    )
    calibrate.add_argument(
        "--input",
        "--input-dir",
        dest="input",
        required=True,
        help="Observation directory containing observations.json or a single observation file.",
    )
    calibrate.add_argument(
        "--board", help="Board JSON path; defaults to <input>/board.json."
    )
    calibrate.add_argument(
        "--thresholds",
        help="Threshold JSON path; defaults to configs/default_thresholds.json.",
    )
    calibrate.add_argument(
        "--max-iter",
        type=int,
        default=50,
        help="Bundle-adjustment iteration limit.",
    )
    calibrate.add_argument(
        "--convergence",
        type=float,
        default=1e-8,
        help="Relative cost-change convergence threshold for bundle adjustment.",
    )
    calibrate.add_argument(
        "--camera-max-iter",
        type=int,
        default=None,
        help="Optional per-camera intrinsic optimization iteration limit.",
    )
    calibrate.add_argument("--seed", type=int, default=0)
    calibrate.add_argument(
        "--ground-truth",
        help="Optional ground-truth JSON; auto-detected as <input>/ground_truth.json.",
    )
    calibrate.add_argument("--report", required=True, help="Output report JSON path.")
    calibrate.set_defaults(handler=command_calibrate)

    verify = subparsers.add_parser(
        "verify",
        help="Independently re-read a report and recompute key reprojection metrics.",
    )
    verify.add_argument("--report", required=True)
    verify.add_argument("--input", required=True)
    verify.add_argument("--board", default=None)
    verify.set_defaults(handler=command_verify)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except CalibrationError as error:
        _print_error(error)
        return int(error.exit_code)
    except (ValueError, KeyError, TypeError) as error:
        wrapped = CalibrationError(
            "INTERNAL_VALIDATION_ERROR",
            str(error),
            exit_code=3,
        )
        _print_error(wrapped)
        return wrapped.exit_code
    except Exception as error:  # pragma: no cover - final safety net for the CLI contract
        wrapped = CalibrationError(
            "UNEXPECTED_INTERNAL_ERROR",
            f"{type(error).__name__}: {error}",
            exit_code=5,
        )
        _print_error(wrapped)
        return wrapped.exit_code


if __name__ == "__main__":
    raise SystemExit(main())

