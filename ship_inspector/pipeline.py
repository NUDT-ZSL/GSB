from __future__ import annotations

from pathlib import Path
from typing import Any

from .calibration import (
    build_calibration,
    write_candidate_artifact,
)
from .constants import (
    DEFAULT_CALIBRATION_COUNT,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_ECE_BINS,
    DEFAULT_HEIGHT,
    DEFAULT_IMAGE_COUNT,
    DEFAULT_LOCATION_IOU_THRESHOLD,
    DEFAULT_MATCH_IOU,
    DEFAULT_MAX_SHIFT_PX,
    DEFAULT_MIN_CLASS_SAMPLES,
    DEFAULT_MIN_IOU_GAIN,
    DEFAULT_REGRESSION_IOU,
    DEFAULT_SEED,
    DEFAULT_WIDTH,
)
from .evaluate import evaluate_test_set
from .localization import build_localization_artifacts
from .review import build_review_queue
from .storage import persist_all_segments, history
from .synth import generate_dataset
from .util import BusinessError, ensure_dir, read_json, write_json


def workspace_paths(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
) -> dict[str, Path]:
    return {
        "synth": ensure_dir(synth_dir),
        "calib": ensure_dir(calib_dir),
        "report": ensure_dir(report_dir),
        "db": ensure_dir(db_dir),
    }


def stage_synth(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    seed: int = DEFAULT_SEED,
    image_count: int = DEFAULT_IMAGE_COUNT,
    calibration_count: int = DEFAULT_CALIBRATION_COUNT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    return generate_dataset(
        paths["synth"],
        paths["calib"],
        seed=seed,
        image_count=image_count,
        calibration_count=calibration_count,
        width=width,
        height=height,
    )


def stage_calibrate(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    match_iou: float = DEFAULT_MATCH_IOU,
    min_class_samples: int = DEFAULT_MIN_CLASS_SAMPLES,
    ece_bins: int = DEFAULT_ECE_BINS,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    manifest_path = paths["synth"] / "manifest.json"
    split_path = paths["calib"] / "split.json"
    calibration, calibration_candidates, test_candidates = build_calibration(
        manifest_path,
        split_path,
        paths["synth"],
        match_iou=match_iou,
        min_class_samples=min_class_samples,
        bin_count=ece_bins,
    )
    split = read_json(split_path, "数据划分")
    write_json(paths["calib"] / "calibration.json", calibration)
    write_candidate_artifact(
        paths["calib"] / "candidates_calibration.json",
        "calibration",
        calibration_candidates,
        split["calibration_image_ids"],
    )
    write_candidate_artifact(
        paths["calib"] / "candidates_test.json",
        "test",
        test_candidates,
        split["test_image_ids"],
    )
    return {
        "calibration": str(paths["calib"] / "calibration.json"),
        "candidates_calibration": str(
            paths["calib"] / "candidates_calibration.json"
        ),
        "candidates_test": str(paths["calib"] / "candidates_test.json"),
        "parameter_version": calibration["parameter_version"],
        "fallback_classes": calibration["fallback_classes"],
    }


def stage_locate(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    regression_iou: float = DEFAULT_REGRESSION_IOU,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    calibration = read_json(paths["calib"] / "calibration.json", "温度校准参数")
    match_iou = float(calibration.get("match_iou", DEFAULT_MATCH_IOU))
    localization, calibration_payload, test_payload = build_localization_artifacts(
        paths["calib"] / "candidates_calibration.json",
        paths["calib"] / "candidates_test.json",
        paths["calib"] / "calibration.json",
        paths["synth"] / "manifest.json",
        paths["calib"] / "split.json",
        paths["synth"],
        regression_iou=regression_iou,
        match_iou=match_iou,
    )
    write_json(paths["calib"] / "localization.json", localization)
    write_json(paths["calib"] / "located_calibration.json", calibration_payload)
    write_json(paths["calib"] / "located_test.json", test_payload)
    return {
        "localization": str(paths["calib"] / "localization.json"),
        "located_calibration": str(paths["calib"] / "located_calibration.json"),
        "located_test": str(paths["calib"] / "located_test.json"),
        "parameters_version": localization["parameters_version"],
        "class_parameters": localization["class_parameters"],
    }


def stage_review(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    location_iou_threshold: float = DEFAULT_LOCATION_IOU_THRESHOLD,
    min_iou_gain: float = DEFAULT_MIN_IOU_GAIN,
    max_shift_px: float = DEFAULT_MAX_SHIFT_PX,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    manifest_path = paths["synth"] / "manifest.json"
    test_review = build_review_queue(
        paths["calib"] / "located_test.json",
        manifest_path,
        confidence_threshold=confidence_threshold,
        location_iou_threshold=location_iou_threshold,
        min_iou_gain=min_iou_gain,
        max_shift_px=max_shift_px,
    )
    calibration_review = build_review_queue(
        paths["calib"] / "located_calibration.json",
        manifest_path,
        confidence_threshold=confidence_threshold,
        location_iou_threshold=location_iou_threshold,
        min_iou_gain=min_iou_gain,
        max_shift_px=max_shift_px,
    )
    test_path = paths["report"] / "review_queue.json"
    calibration_path = paths["report"] / "review_queue_calibration.json"
    write_json(test_path, test_review)
    write_json(calibration_path, calibration_review)
    return {
        "review_queue": str(test_path),
        "review_queue_calibration": str(calibration_path),
        "review_version": test_review["review_version"],
        "review_count": test_review["review_count"],
    }


def stage_evaluate(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    payload = evaluate_test_set(
        paths["calib"] / "located_test.json",
        paths["calib"] / "calibration.json",
        paths["report"] / "review_queue.json",
        paths["synth"] / "manifest.json",
        paths["calib"] / "split.json",
        paths["report"] / "evaluation.json",
        paths["report"] / "evaluation_report.md",
        paths["report"] / "reliability_curve.csv",
    )
    return {
        "evaluation": str(paths["report"] / "evaluation.json"),
        "report": str(paths["report"] / "evaluation_report.md"),
        "reliability_curve": str(paths["report"] / "reliability_curve.csv"),
        "primary_contributor": payload["mechanism"]["primary_contributor"],
        "ece_before": payload["reliability"]["overall"]["before"]["ece"],
        "ece_after": payload["reliability"]["overall"]["after"]["ece"],
        "mean_iou_before": payload["localization"]["mean_iou_before"],
        "mean_iou_after": payload["localization"]["mean_iou_after"],
        "review_count": payload["review"]["review_count"],
        "review_true_defect_ratio": payload["review"]["true_defect_ratio"],
    }


def stage_persist(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    voyage: str | None = None,
    segment: str | None = None,
    force_new: bool = False,
) -> dict[str, Any]:
    paths = workspace_paths(synth_dir, calib_dir, report_dir, db_dir)
    split = read_json(paths["calib"] / "split.json", "数据划分")
    return persist_all_segments(
        paths["db"] / "inspection.db",
        paths["synth"] / "manifest.json",
        paths["calib"] / "calibration.json",
        paths["calib"] / "localization.json",
        paths["report"] / "review_queue.json",
        split["test_image_ids"],
        voyage_filter=voyage,
        segment_filter=segment,
        force_new=force_new,
        result_path=paths["db"] / "persist_result.json",
    )


def stage_history(
    db_dir: str | Path,
    voyage: str | None = None,
    segment: str | None = None,
) -> dict[str, Any]:
    return history(Path(db_dir) / "inspection.db", voyage=voyage, segment=segment)


def run_all(
    synth_dir: str | Path,
    calib_dir: str | Path,
    report_dir: str | Path,
    db_dir: str | Path,
    seed: int = DEFAULT_SEED,
    image_count: int = DEFAULT_IMAGE_COUNT,
    calibration_count: int = DEFAULT_CALIBRATION_COUNT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    result["synth"] = stage_synth(
        synth_dir,
        calib_dir,
        report_dir,
        db_dir,
        seed=seed,
        image_count=image_count,
        calibration_count=calibration_count,
        width=width,
        height=height,
    )
    result["calibrate"] = stage_calibrate(synth_dir, calib_dir, report_dir, db_dir)
    result["locate"] = stage_locate(synth_dir, calib_dir, report_dir, db_dir)
    result["review"] = stage_review(synth_dir, calib_dir, report_dir, db_dir)
    result["evaluate"] = stage_evaluate(synth_dir, calib_dir, report_dir, db_dir)
    result["persist"] = stage_persist(synth_dir, calib_dir, report_dir, db_dir)
    return result
