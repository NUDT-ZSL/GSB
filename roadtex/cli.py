"""Command-line interface for generation, restoration and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .constants import DEFAULT_ATLAS_SIZE, DEFAULT_IMAGE_SIZE, DEFAULT_SEED
from .errors import RoadTexError, fail
from .generator import generate_dataset
from .io import read_json, write_json
from .pipeline import (
    incremental_recompute,
    run_full_pipeline,
    verify_incremental,
)


def _object_argument(value: str | None, field: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if value.startswith("@"):
        path = Path(value[1:])
        return read_json(path)
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        fail("E_SCHEMA", f"{field} must be JSON: {exc}", field=field)
    if not isinstance(payload, dict):
        fail("E_SCHEMA", f"{field} must decode to an object", field=field)
    return payload


def _progress_printer(verbose: bool):
    if not verbose:
        return None

    def callback(stage: str, payload: dict[str, Any]) -> None:
        print(
            json.dumps(
                {"stage": stage, **payload},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
            flush=True,
        )

    return callback


def _add_common_processing_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--thresholds",
        help="Threshold JSON object or @path to JSON",
    )
    parser.add_argument(
        "--parameters",
        help="Processing-parameter JSON object or @path to JSON",
    )
    parser.add_argument("--verbose", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="roadtex",
        description="Multi-view road surface restoration and simulator texture export",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate fixed-seed sample data")
    generate.add_argument("--output", required=True)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--views", type=int, default=6)
    generate.add_argument("--width", type=int, default=DEFAULT_IMAGE_SIZE[0])
    generate.add_argument("--height", type=int, default=DEFAULT_IMAGE_SIZE[1])
    generate.add_argument("--atlas-width", type=int, default=DEFAULT_ATLAS_SIZE[0])
    generate.add_argument("--atlas-height", type=int, default=DEFAULT_ATLAS_SIZE[1])

    run = subparsers.add_parser("run", help="Run the full multi-view pipeline")
    run.add_argument("--dataset", required=True)
    run.add_argument("--output", required=True)
    run.add_argument("--full", action="store_true", help="Explicit full-run flag")
    _add_common_processing_options(run)

    incremental = subparsers.add_parser(
        "incremental", help="Recompute a changed view against a full baseline"
    )
    incremental.add_argument("--dataset", required=True)
    incremental.add_argument("--baseline", required=True)
    incremental.add_argument("--output", required=True)
    incremental.add_argument("--view", required=True)
    incremental.add_argument("--image", help="Replacement photo for the changed view")
    incremental.add_argument("--camera", help="Replacement camera JSON")
    _add_common_processing_options(incremental)

    verify = subparsers.add_parser("verify", help="Compare incremental and full results")
    verify.add_argument("--incremental", required=True)
    verify.add_argument("--full", required=True)

    inspect = subparsers.add_parser("inspect", help="Print verification report summary")
    inspect.add_argument("--output", required=True)

    acceptance = subparsers.add_parser(
        "acceptance", help="Generate, run baseline, run incremental and verify"
    )
    acceptance.add_argument("--output", required=True)
    acceptance.add_argument("--seed", type=int, default=DEFAULT_SEED)
    acceptance.add_argument("--width", type=int, default=240)
    acceptance.add_argument("--height", type=int, default=180)
    acceptance.add_argument("--atlas-width", type=int, default=192)
    acceptance.add_argument("--atlas-height", type=int, default=192)
    acceptance.add_argument("--verbose", action="store_true")
    return parser


def _print_payload(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _run_acceptance(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.output)
    root.mkdir(parents=True, exist_ok=True)
    dataset_dir = root / "dataset"
    baseline_dir = root / "baseline"
    incremental_dir = root / "incremental"
    full_dir = root / "full"
    generate_dataset(
        dataset_dir,
        seed=args.seed,
        view_count=6,
        image_width=args.width,
        image_height=args.height,
        atlas_width=args.atlas_width,
        atlas_height=args.atlas_height,
    )
    baseline = run_full_pipeline(
        dataset_dir,
        baseline_dir,
        progress=_progress_printer(args.verbose),
    )
    image_path = dataset_dir / "views" / "view_000.png"
    image = np.asarray(Image.open(image_path).convert("RGB"), dtype=np.uint8)
    changed = image.copy()
    y0 = max(0, args.height // 4)
    y1 = min(args.height, args.height * 3 // 4)
    x0 = max(0, args.width // 6)
    x1 = min(args.width, args.width * 5 // 6)
    changed[y0:y1, x0:x1] = np.clip(
        changed[y0:y1, x0:x1].astype(np.int16) + 10, 0, 255
    ).astype(np.uint8)
    changed_path = root / "changed_view_000.png"
    Image.fromarray(changed).save(changed_path)
    incremental = incremental_recompute(
        dataset_dir,
        baseline_dir,
        incremental_dir,
        view_id="view_000",
        image_path=changed_path,
        progress=_progress_printer(args.verbose),
    )
    full = run_full_pipeline(
        dataset_dir,
        full_dir,
        image_overrides={"view_000": changed_path},
        progress=_progress_printer(args.verbose),
    )
    consistency = verify_incremental(incremental_dir, full_dir)
    result = {
        "ok": bool(
            baseline["status"] == "pass"
            and incremental["status"] == "pass"
            and full["status"] == "pass"
            and consistency["ok"]
        ),
        "baseline_status": baseline["status"],
        "incremental_status": incremental["status"],
        "full_after_change_status": full["status"],
        "incremental_affected": incremental.get("incremental"),
        "consistency": consistency,
        "report": str(incremental_dir / "reports" / "verification_report.json"),
        "texture": str(incremental_dir / "simulator" / "surface_atlas.png"),
    }
    write_json(root / "acceptance_summary.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            manifest = generate_dataset(
                args.output,
                seed=args.seed,
                view_count=args.views,
                image_width=args.width,
                image_height=args.height,
                atlas_width=args.atlas_width,
                atlas_height=args.atlas_height,
            )
            _print_payload(
                {
                    "ok": True,
                    "dataset": args.output,
                    "dataset_id": manifest["dataset_id"],
                    "views": len(manifest["views"]),
                    "stain_regions": len(manifest["stain_regions"]),
                }
            )
            return 0
        if args.command == "run":
            report = run_full_pipeline(
                args.dataset,
                args.output,
                thresholds=_object_argument(args.thresholds, "thresholds"),
                parameters=_object_argument(args.parameters, "parameters"),
                progress=_progress_printer(args.verbose),
            )
            _print_payload(
                {
                    "ok": report["status"] == "pass",
                    "status": report["status"],
                    "report": str(Path(args.output) / "reports" / "verification_report.json"),
                    "texture": str(Path(args.output) / "simulator" / "surface_atlas.png"),
                    "failure_count": len(report["failures"]),
                }
            )
            return 0 if report["status"] == "pass" else 1
        if args.command == "incremental":
            camera_payload = read_json(Path(args.camera)) if args.camera else None
            report = incremental_recompute(
                args.dataset,
                args.baseline,
                args.output,
                view_id=args.view,
                image_path=Path(args.image) if args.image else None,
                camera_payload=camera_payload,
                thresholds=_object_argument(args.thresholds, "thresholds"),
                parameters=_object_argument(args.parameters, "parameters"),
                progress=_progress_printer(args.verbose),
            )
            _print_payload(
                {
                    "ok": report["status"] == "pass",
                    "status": report["status"],
                    "incremental": report.get("incremental"),
                    "report": str(Path(args.output) / "reports" / "verification_report.json"),
                }
            )
            return 0 if report["status"] == "pass" else 1
        if args.command == "verify":
            result = verify_incremental(args.incremental, args.full)
            _print_payload({"ok": result["ok"], **result})
            return 0 if result["ok"] else 1
        if args.command == "inspect":
            report = read_json(
                Path(args.output) / "reports" / "verification_report.json"
            )
            _print_payload(
                {
                    "ok": report["status"] == "pass",
                    "status": report["status"],
                    "dataset_id": report["dataset_id"],
                    "run_mode": report["run_mode"],
                    "failure_count": len(report["failures"]),
                    "views": [
                        {
                            "view_id": view["view_id"],
                            "ssim": view["ssim"],
                            "stain_residual": view["stain_residual"],
                            "reflection_suppression_ratio": view[
                                "reflection_suppression_ratio"
                            ],
                            "marking_edge_mean_px": view[
                                "marking_edge_mean_px"
                            ],
                        }
                        for view in report["views"]
                    ],
                }
            )
            return 0 if report["status"] == "pass" else 1
        if args.command == "acceptance":
            result = _run_acceptance(args)
            _print_payload(result)
            return 0 if result["ok"] else 1
        parser.error(f"Unknown command {args.command!r}")
        return 2
    except RoadTexError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        error = RoadTexError("E_SCHEMA", str(exc))
        print(json.dumps(error.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

