"""Command-line entry point for local operation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .api import create_app
from .config import MODE_WINDOWS, PIPELINE_VERSION
from .errors import PipelineError
from .pipeline import (
    adjust_run,
    compare_runs,
    ensure_fixtures,
    full_recompute_from,
    get_run_report,
    resume_run,
    start_full_run,
)
from .reports import crop_report, motion_report, quality_report, reuse_report
from .synthetic import generate_fixtures


def _config_patch(args: argparse.Namespace) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if args.mode is not None:
        patch["smoothing_mode"] = args.mode
    if args.target_width is not None:
        patch["target_width"] = args.target_width
    if args.target_height is not None:
        patch["target_height"] = args.target_height
    if args.min_crop_ratio is not None:
        patch["min_crop_ratio"] = args.min_crop_ratio
    if args.max_fill_ratio is not None:
        patch["max_fill_ratio"] = args.max_fill_ratio
    return patch


def _print(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="product-pipeline",
        description=(
            "Offline rolling-shutter correction, stabilization, quality audit, "
            "incremental recompute, and local Flask API."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {PIPELINE_VERSION}"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="workspace root (defaults to the repository root)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate fixed-seed fixtures")
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument("--frames", type=int, default=20)
    generate.add_argument("--force", action="store_true")

    run = subparsers.add_parser(
        "run", aliases=["process"], help="start a full processing run"
    )
    run.add_argument("--mode", choices=sorted(MODE_WINDOWS), default=None)
    run.add_argument("--target-width", type=int, default=None)
    run.add_argument("--target-height", type=int, default=None)
    run.add_argument("--min-crop-ratio", type=float, default=None)
    run.add_argument("--max-fill-ratio", type=float, default=None)
    run.add_argument("--start-frame", type=int, default=None)
    run.add_argument("--end-frame", type=int, default=None)
    run.add_argument("--max-new-frames", type=int, default=None)

    adjust = subparsers.add_parser(
        "adjust", help="recompute only a frame interval over a saved baseline"
    )
    adjust.add_argument("--base-run", required=True)
    adjust.add_argument("--start-frame", type=int, required=True)
    adjust.add_argument("--end-frame", type=int, required=True)
    adjust.add_argument("--mode", choices=sorted(MODE_WINDOWS), default=None)
    adjust.add_argument("--target-width", type=int, default=None)
    adjust.add_argument("--target-height", type=int, default=None)
    adjust.add_argument("--min-crop-ratio", type=float, default=None)
    adjust.add_argument("--max-fill-ratio", type=float, default=None)
    adjust.add_argument("--max-new-frames", type=int, default=None)

    resume = subparsers.add_parser(
        "resume", help="continue a paused run from its first incomplete frame"
    )
    resume.add_argument("run_id")
    resume.add_argument("--max-new-frames", type=int, default=None)

    full = subparsers.add_parser(
        "full-recompute",
        help="reprocess every frame using a run's persisted per-frame configuration",
    )
    full.add_argument("source_run_id")
    full.add_argument("--max-new-frames", type=int, default=None)

    compare = subparsers.add_parser("compare", help="compare two runs frame by frame")
    compare.add_argument("left_run_id")
    compare.add_argument("right_run_id")
    compare.add_argument("--start-frame", type=int, default=None)
    compare.add_argument("--end-frame", type=int, default=None)

    report = subparsers.add_parser("report", help="read persisted reports")
    report.add_argument("run_id")
    report.add_argument(
        "--type",
        choices=["summary", "quality", "crops", "reuse", "motion"],
        default="summary",
    )
    report.add_argument("--start-frame", type=int, default=None)
    report.add_argument("--end-frame", type=int, default=None)
    report.add_argument("--output", type=Path, default=None)

    list_runs = subparsers.add_parser("list", help="list known runs")
    list_runs.add_argument("--limit", type=int, default=100)

    serve = subparsers.add_parser("serve", help="start the local Flask server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)
    serve.add_argument("--debug", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            metadata = generate_fixtures(
                args.root,
                seed=args.seed,
                frame_count=args.frames,
                force=args.force,
            )
            _print(
                {
                    "seed": metadata["seed"],
                    "frame_count": metadata["frame_count"],
                    "width": metadata["width"],
                    "height": metadata["height"],
                    "readout": metadata["readout"],
                    "scene": metadata["scene"],
                }
            )
            return 0
        if args.command == "run":
            summary = start_full_run(
                args.root,
                config_patch=_config_patch(args),
                start_frame=args.start_frame,
                end_frame=args.end_frame,
                max_new_frames=args.max_new_frames,
            )
            _print(summary)
            return 0
        if args.command == "adjust":
            summary = adjust_run(
                args.base_run,
                _config_patch(args),
                args.start_frame,
                args.end_frame,
                root=args.root,
                max_new_frames=args.max_new_frames,
            )
            _print(summary)
            return 0
        if args.command == "resume":
            _print(
                resume_run(
                    args.run_id,
                    args.root,
                    max_new_frames=args.max_new_frames,
                )
            )
            return 0
        if args.command == "full-recompute":
            _print(
                full_recompute_from(
                    args.source_run_id,
                    args.root,
                    max_new_frames=args.max_new_frames,
                )
            )
            return 0
        if args.command == "compare":
            _print(
                compare_runs(
                    args.left_run_id,
                    args.right_run_id,
                    args.root,
                    args.start_frame,
                    args.end_frame,
                )
            )
            return 0
        if args.command == "report":
            if args.type == "summary":
                data = get_run_report(args.run_id, args.root)
            elif args.type == "quality":
                data = quality_report(
                    args.run_id,
                    args.root,
                    args.start_frame,
                    args.end_frame,
                )
            elif args.type == "crops":
                data = crop_report(
                    args.run_id,
                    args.root,
                    args.start_frame,
                    args.end_frame,
                )
            elif args.type == "reuse":
                data = reuse_report(
                    args.run_id,
                    args.root,
                    args.start_frame,
                    args.end_frame,
                )
            else:
                data = motion_report(
                    args.run_id,
                    args.root,
                    args.start_frame,
                    args.end_frame,
                )
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                _print({"written": str(args.output)})
            else:
                _print(data)
            return 0
        if args.command == "list":
            from .config import default_paths
            from .db import Repository

            repository = Repository(default_paths(args.root)["database"])
            _print({"runs": repository.list_runs(args.limit)})
            return 0
        if args.command == "serve":
            app = create_app(args.root)
            app.run(host=args.host, port=args.port, debug=args.debug)
            return 0
        parser.error(f"unknown command {args.command}")
    except PipelineError as exc:
        _print({"ok": False, "error": exc.to_dict()})
        return 2
    except ValueError as exc:
        from .errors import from_value_error

        error = from_value_error(exc)
        _print({"ok": False, "error": error.to_dict()})
        return 2
    except Exception as exc:
        _print(
            {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": str(exc),
                },
            }
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
