#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pavement_pipeline import PipelineConfig, SampleError, run_pipeline
from pavement_pipeline.storage import read_section_conclusions, read_section_runs


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic pavement seam correction, fusion, damage and conclusion pipeline."
    )
    parser.add_argument("--seed", type=int, default=42, help="integer seed for sample generation")
    parser.add_argument(
        "--output-dir",
        "--out-dir",
        dest="output_dir",
        default="outputs",
        help="directory for images, tables and SQLite conclusions",
    )
    parser.add_argument("--section-id", default=None, help="road section identifier")
    parser.add_argument("--batch-id", default="default", help="batch identifier")
    parser.add_argument("--db-path", default=None, help="optional shared SQLite conclusion database")
    parser.add_argument("--sample", default=None, help="load an existing sample.npz instead of generating")
    parser.add_argument("--search-radius", type=int, default=6)
    parser.add_argument("--blend-half-width", type=int, default=10)
    parser.add_argument("--metric-band-width", type=int, default=10)
    parser.add_argument("--variance-window", type=int, default=5)
    parser.add_argument(
        "--brightness-tol",
        "--brightness-tolerance",
        dest="brightness_tol",
        type=float,
        default=4.5,
    )
    parser.add_argument(
        "--variance-tol",
        "--variance-tolerance",
        dest="variance_tol",
        type=float,
        default=8.0,
    )
    parser.add_argument("--artifact-threshold", type=float, default=2.0)
    parser.add_argument("--detection-threshold", type=float, default=24.0)
    parser.add_argument("--detection-contrast-sigma", type=float, default=4.0)
    parser.add_argument("--detection-window", type=int, default=7)
    parser.add_argument("--min-damage-area", type=int, default=10)
    parser.add_argument("--mask-dilation", type=int, default=0)
    parser.add_argument("--min-global-recall", type=float, default=0.55)
    parser.add_argument("--min-global-iou", type=float, default=0.45)
    parser.add_argument("--max-global-false-discovery-rate", type=float, default=0.45)
    parser.add_argument("--min-seam-damage-recall", type=float, default=0.40)
    parser.add_argument("--max-seam-false-discovery-rate", type=float, default=0.45)
    parser.add_argument("--max-seam-false-pixels", type=int, default=40)
    parser.add_argument(
        "--check-repeat",
        action="store_true",
        help="run the processing kernel a second time and compare all outputs before saving the report",
    )
    parser.add_argument(
        "--inspect-section",
        metavar="SECTION_ID",
        default=None,
        help="read a submitted section from SQLite and print its seam conclusions",
    )
    parser.add_argument("--inspect-run-id", default=None)
    return parser


def _config_from_args(args: argparse.Namespace) -> PipelineConfig:
    return PipelineConfig(
        search_radius=args.search_radius,
        blend_half_width=args.blend_half_width,
        metric_band_width=args.metric_band_width,
        variance_window=args.variance_window,
        brightness_tolerance=args.brightness_tol,
        variance_tolerance=args.variance_tol,
        artifact_threshold=args.artifact_threshold,
        detection_threshold=args.detection_threshold,
        detection_contrast_sigma=args.detection_contrast_sigma,
        detection_window=args.detection_window,
        min_damage_area=args.min_damage_area,
        mask_dilation=args.mask_dilation,
        min_global_recall=args.min_global_recall,
        min_global_iou=args.min_global_iou,
        max_global_false_discovery_rate=args.max_global_false_discovery_rate,
        min_seam_damage_recall=args.min_seam_damage_recall,
        max_seam_false_discovery_rate=args.max_seam_false_discovery_rate,
        max_seam_false_pixels=args.max_seam_false_pixels,
    )


def _json_print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.inspect_section is not None:
        database = Path(args.db_path) if args.db_path else Path(args.output_dir) / "conclusions.sqlite"
        try:
            runs = read_section_runs(database, args.inspect_section)
            conclusions = read_section_conclusions(
                database,
                args.inspect_section,
                run_id=args.inspect_run_id,
            )
            _json_print(
                {
                    "database": str(database),
                    "section_id": args.inspect_section,
                    "runs": runs,
                    "conclusions": conclusions,
                }
            )
            return 0
        except Exception as exc:
            print(json.dumps({"code": "E_STORAGE", "message": str(exc)}, ensure_ascii=False))
            return 1

    try:
        result = run_pipeline(
            seed=args.seed,
            output_dir=args.output_dir,
            section_id=args.section_id,
            batch_id=args.batch_id,
            config=_config_from_args(args),
            sample=args.sample,
            db_path=args.db_path,
            check_repeat=args.check_repeat,
        )
    except SampleError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False))
        return 2
    except Exception as exc:
        print(
            json.dumps(
                {"code": "E_PIPELINE", "message": str(exc), "type": type(exc).__name__},
                ensure_ascii=False,
            )
        )
        return 1

    _json_print(
        {
            "status": "ok",
            "run_id": result.summary["run_id"],
            "section_id": result.section_id,
            "batch_id": result.batch_id,
            "seed": result.seed,
            "output_dir": str(result.output_dir),
            "database": str(result.db_path),
            "mask_metrics": result.summary["mask_metrics"],
            "artifact_statistics": result.summary["artifact_statistics"],
            "qualified_seams": result.summary["qualified_seams"],
            "unqualified_seams": result.summary["unqualified_seams"],
            "comparison": result.comparison,
            "determinism_audit": result.summary["determinism_audit"],
            "outputs": result.outputs,
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
