from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .evaluator import run_evaluation
from .generator import DEFAULT_SEED, generate_session
from .incremental import run_incremental
from .io_utils import read_json, reset_output_directory, sha256_file, write_json
from .metrics import load_thresholds


STABLE_COMPARISON_FILES = (
    "region_scores.csv",
    "over_limit_regions.csv",
    "region_conclusions.csv",
    "region_histograms.json",
    "consistency_report.json",
    "truth_alignment.json",
    "report.json",
    "state/snapshot.json",
)


def _compare_outputs(
    left: Path,
    right: Path,
) -> list[dict[str, str]]:
    differences: list[dict[str, str]] = []
    for relative in STABLE_COMPARISON_FILES:
        left_path = left / relative
        right_path = right / relative
        if not left_path.exists() or not right_path.exists():
            differences.append(
                {
                    "file": relative,
                    "detail": "missing in one output",
                }
            )
            continue
        if sha256_file(left_path) != sha256_file(right_path):
            differences.append(
                {
                    "file": relative,
                    "detail": "sha256 differs",
                }
            )
    for band in ("under", "normal", "over"):
        for name in (
            "laplacian_energy.npy",
            "brightness_deviation.npy",
            "sharpness_component.npy",
            "exposure_suitability_component.npy",
            "pixel_risk_score.npy",
            "pixel_exposure_deviation.npy",
        ):
            relative = f"scores/{band}/{name}"
            left_path = left / relative
            right_path = right / relative
            if not left_path.exists() or not right_path.exists():
                differences.append(
                    {
                        "file": relative,
                        "detail": "missing metric array",
                    }
                )
                continue
            if sha256_file(left_path) != sha256_file(right_path):
                differences.append(
                    {
                        "file": relative,
                        "detail": "sha256 differs",
                    }
                )
    return differences


def _make_replacement_image(
    session_dir: Path,
    destination: Path,
    region_bbox: list[int],
) -> Path:
    with Image.open(session_dir / "images" / "over.png") as image:
        pixels = np.asarray(image.convert("L"), dtype=np.uint8).copy()
    x, y, width, height = region_bbox
    patch = pixels[y : y + height, x : x + width]
    pixels[y : y + height, x : x + width] = np.clip(
        255 - patch.astype(np.int16), 0, 255
    ).astype(np.uint8)
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels, mode="L").save(destination, format="PNG")
    return destination


def verify_pipeline(
    workdir: Path,
    config_path: Path,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    reset_output_directory(
        workdir,
        extra_markers=("session/manifest.json",),
    )
    session_dir = generate_session(workdir / "session", seed=seed, overwrite=True)
    config = load_thresholds(config_path)
    checks: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, detail: str) -> None:
        checks.append(
            {
                "id": check_id,
                "passed": bool(passed),
                "detail": detail,
            }
        )

    full_dir = workdir / "full"
    full_state = run_evaluation(session_dir, config, full_dir)
    full_report = read_json(full_dir / "report.json")
    add(
        "baseline_complete",
        full_state["status"] == "complete",
        f"completed {full_state['progress']['completed']}/{full_state['progress']['total']}",
    )
    add(
        "baseline_consistency",
        bool(full_report["consistency"]["ok"]),
        f"failed checks={full_report['consistency']['failed_count']}",
    )
    add(
        "truth_alignment",
        bool(full_report["truth_alignment"]["all_match"]),
        (
            f"discernible={full_report['truth_alignment']['discernible_match_count']}, "
            f"primary={full_report['truth_alignment']['primary_factor_match_count']}, "
            f"over_bands={full_report['truth_alignment']['over_bands_match_count']}"
        ),
    )
    marker_ids = {
        row["region_id"]
        for row in full_report["conclusions"]
        if row["all_dark_marker"] or row["local_highlight_marker"]
    }
    add(
        "marker_conclusions_present",
        marker_ids
        == {"all_dark_marker", "local_highlight_marker"}
        and marker_ids.issubset(
            {row["region_id"] for row in full_report["conclusions"]}
        ),
        f"markers={sorted(marker_ids)}",
    )

    interrupted_dir = workdir / "interrupted"
    interrupted_state = run_evaluation(
        session_dir,
        config,
        interrupted_dir,
        interrupt_after_regions=2,
    )
    add(
        "interruption_persisted_progress",
        interrupted_state["status"] == "interrupted"
        and interrupted_state["progress"]["completed"] == 2,
        (
            f"status={interrupted_state['status']}, "
            f"completed={interrupted_state['progress']['completed']}"
        ),
    )
    resumed_state = run_evaluation(
        session_dir,
        config,
        interrupted_dir,
        resume=True,
    )
    add(
        "resume_completed",
        resumed_state["status"] == "complete",
        f"completed {resumed_state['progress']['completed']}/{resumed_state['progress']['total']}",
    )
    resume_differences = _compare_outputs(full_dir, interrupted_dir)
    add(
        "resume_matches_uninterrupted",
        not resume_differences,
        f"differences={len(resume_differences)}",
    )

    repeat_dir = workdir / "repeat"
    run_evaluation(session_dir, config, repeat_dir)
    repeat_differences = _compare_outputs(full_dir, repeat_dir)
    add(
        "repeat_run_reproducible",
        not repeat_differences,
        f"differences={len(repeat_differences)}",
    )

    threshold_dir = workdir / "incremental_threshold"
    threshold_report = run_incremental(
        session_dir,
        full_dir,
        threshold_dir,
        config,
        threshold_delta=-0.20,
    )
    threshold_report_data = read_json(threshold_dir / "incremental_report.json")
    add(
        "threshold_incremental_verified",
        bool(threshold_report["accepted"])
        and bool(threshold_report_data["full_compare"]["match"]),
        (
            f"accepted={threshold_report['accepted']}, "
            f"differences={threshold_report_data['full_compare']['difference_count']}"
        ),
    )
    add(
        "threshold_reuse_and_recommendation_update",
        threshold_report_data["recomputation"]["region_band_metrics_recomputed"] == 0
        and len(
            threshold_report_data["threshold_update"]["changed_recommendations"]
        )
        > 0,
        (
            "metric arrays reused, "
            f"changed recommendations={len(threshold_report_data['threshold_update']['changed_recommendations'])}"
        ),
    )
    threshold_score_differences = _compare_outputs(full_dir, threshold_dir)
    metric_differences = [
        item
        for item in threshold_score_differences
        if item["file"].startswith("scores/")
    ]
    add(
        "threshold_change_reuses_metric_arrays",
        not metric_differences,
        f"metric array differences={len(metric_differences)}",
    )

    manifest = read_json(session_dir / "manifest.json")
    faded_region = next(
        region for region in manifest["regions"] if region["id"] == "stamp_edge_faded"
    )
    replacement_path = _make_replacement_image(
        session_dir,
        workdir / "replacement_over.png",
        faded_region["bbox"],
    )
    image_dir = workdir / "incremental_image"
    image_report = run_incremental(
        session_dir,
        full_dir,
        image_dir,
        config,
        replacement_band="over",
        replacement_path=replacement_path,
    )
    image_report_data = read_json(image_dir / "incremental_report.json")
    add(
        "image_incremental_verified",
        bool(image_report["accepted"])
        and bool(image_report_data["full_compare"]["match"]),
        (
            f"accepted={image_report['accepted']}, "
            f"differences={image_report_data['full_compare']['difference_count']}"
        ),
    )
    add(
        "only_affected_region_recomputed",
        image_report_data["replacement"]["changed_region_count"] == 1
        and image_report_data["recomputation"]["region_band_metrics_recomputed"] == 1,
        (
            f"changed regions={image_report_data['replacement']['changed_region_count']}, "
            f"recomputed region-bands={image_report_data['recomputation']['region_band_metrics_recomputed']}"
        ),
    )

    report = {
        "schema_version": "artwork-verification-report-v1",
        "seed": seed,
        "config_sha256": sha256_file(config_path),
        "all_checks_passed": all(check["passed"] for check in checks),
        "check_count": len(checks),
        "failed_count": sum(1 for check in checks if not check["passed"]),
        "checks": checks,
        "artifacts": {
            "session": str(session_dir.relative_to(workdir)),
            "full": str(full_dir.relative_to(workdir)),
            "resumed": str(interrupted_dir.relative_to(workdir)),
            "repeat": str(repeat_dir.relative_to(workdir)),
            "incremental_threshold": str(threshold_dir.relative_to(workdir)),
            "incremental_image": str(image_dir.relative_to(workdir)),
        },
        "resume_differences": resume_differences,
        "repeat_differences": repeat_differences,
        "threshold_metric_differences": metric_differences,
    }
    write_json(workdir / "verification_report.json", report)
    return report
