"""End-to-end frame processing, analysis, evaluation and persistence."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .alerts import default_thresholds, evaluate_alerts
from .denoise import bilateral_filter
from .evaluation import (
    build_wrap_records,
    evaluate_control_points,
    evaluate_frame_geometry,
    evaluate_pose,
    evaluate_tracking,
    _sha256_array,
)
from .geometry import (
    GeometryError,
    canonicalize_calibration,
    undistort_image,
    undistort_mask,
    validate_calibration,
)
from .pose import solve_attitude
from .storage import BatchStore
from .tracking import track_frame
from .trend import analyze_trends, default_trend_config
from .utils import deep_merge, json_safe, read_json, write_json


def default_processing_config() -> dict[str, Any]:
    return {
        "tracking": {
            "min_matched_points": 4,
            "max_match_rms_px": 2.2,
            "highpass_threshold": 30.0,
            "marker_min_fill": 0.32,
            "marker_max_aspect": 1.75,
            "max_candidates": 12,
            "line_angle_min_deg": 60.0,
            "line_angle_max_deg": 120.0,
            "line_angle_step_deg": 0.15,
            "glare_loss_threshold": 0.18,
            "fog_loss_threshold": 0.38,
        },
        "trend": default_trend_config(),
        "thresholds": default_thresholds(),
        "validation": {
            "tracking_error_tolerance_px": 2.0,
            "pose_error_tolerance_deg": 1.0,
            "require_all_frames_retained": True,
        },
        "artifacts": {
            "save_denoised": True,
            "save_residual_npy": True,
            "residual_visual_gain": 0.0,
        },
    }


def load_processing_config(path: str | Path | None = None) -> dict[str, Any]:
    config = default_processing_config()
    if path:
        override = read_json(path)
        config = deep_merge(config, override)
    return config


def _load_gray(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("L"), dtype=np.uint8).copy()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _save_residual(
    residual: np.ndarray,
    npy_path: Path,
    png_path: Path,
) -> dict[str, float]:
    np.save(npy_path, residual.astype(np.float32), allow_pickle=False)
    maximum = float(np.max(residual)) if residual.size else 0.0
    normalized = residual / maximum if maximum > 0 else np.zeros_like(residual)
    visual = np.clip(np.rint(normalized * 255.0), 0, 255).astype(np.uint8)
    Image.fromarray(visual, mode="L").save(png_path, format="PNG", optimize=False)
    return {
        "max_px": maximum,
        "mean_px": float(np.mean(residual)) if residual.size else 0.0,
        "rms_px": float(np.sqrt(np.mean(residual**2))) if residual.size else 0.0,
    }


def _save_overlay(
    corrected: np.ndarray,
    mask: np.ndarray,
    tracking: dict[str, Any],
    path: Path,
) -> None:
    base = np.repeat(corrected[:, :, None], 3, axis=2).astype(np.float64)
    covered = mask > 0
    tint = np.zeros_like(base)
    tint[:, :, 0] = 235.0
    tint[:, :, 1] = 62.0
    tint[:, :, 2] = 42.0
    alpha = 0.52
    base[covered] = base[covered] * (1.0 - alpha) + tint[covered] * alpha
    image = Image.fromarray(np.clip(np.rint(base), 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(image)
    for item in tracking.get("features", []):
        x = float(item["x"])
        y = float(item["y"])
        radius = 6.5
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=(40, 245, 90), width=2)
        draw.text((x + 8, y - 8), str(item["id"]), fill=(40, 245, 90))
    if tracking.get("status") != "tracked":
        draw.rectangle((4, 4, 192, 27), fill=(20, 20, 20), outline=(245, 80, 60))
        draw.text((9, 8), f"LOST {tracking.get('reason_code')}", fill=(255, 210, 80))
    image.save(path, format="PNG", optimize=False)


def _frame_sha(corrected: np.ndarray) -> str:
    return _sha256_array(corrected)


def _error_result(
    *,
    batch_id: str,
    buoy_id: str,
    dataset_path: Path,
    output_dir: Path,
    error: GeometryError | Exception,
    calibration: dict[str, Any] | None,
) -> dict[str, Any]:
    if isinstance(error, GeometryError):
        error_payload = error.to_dict()
    else:
        error_payload = {"code": "E_PROCESS", "parameter": None, "message": str(error)}
    return {
        "schema_version": 1,
        "status": "error",
        "batch_id": batch_id,
        "buoy_id": buoy_id,
        "dataset_path": str(dataset_path),
        "artifact_root": str(output_dir),
        "calibration": json_safe(calibration) if calibration else None,
        "error": error_payload,
        "frames": [],
        "alerts": {"alerts": [], "alert_count": 0},
        "trend_analysis": {"overall": {"label": "insufficient", "label_zh": "数据不足"}},
    }


def process_batch(
    dataset_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    config_path: str | Path | None = None,
    config: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Process one generated batch and return a JSON-safe diagnostic result."""

    dataset_root = Path(dataset_path)
    if dataset_root.is_dir():
        manifest_path = dataset_root / "dataset.json"
        dataset_root = dataset_root.resolve()
    else:
        manifest_path = dataset_root
        dataset_root = manifest_path.parent
        dataset_root = dataset_root.resolve()
    manifest = read_json(manifest_path)
    batch_id = str(manifest["batch_id"])
    buoy_id = str(manifest["buoy_id"])
    scenario = str(manifest.get("scenario", "unknown"))
    seed = int(manifest.get("seed", 0))
    output = Path(output_dir) if output_dir else dataset_root.parent.parent / "results" / batch_id
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for subdir in ("corrected", "denoised", "masks", "residual", "overlays"):
        (output / subdir).mkdir(parents=True, exist_ok=True)

    raw_calibration = manifest.get("calibration", {})
    try:
        calibration = canonicalize_calibration(raw_calibration)
    except GeometryError as exc:
        result = _error_result(
            batch_id=batch_id,
            buoy_id=buoy_id,
            dataset_path=dataset_root,
            output_dir=output,
            error=exc,
            calibration=raw_calibration,
        )
        write_json(output / "result.json", result)
        return result

    cfg = default_processing_config()
    if config_path:
        cfg = deep_merge(cfg, read_json(config_path))
    if config:
        cfg = deep_merge(cfg, config)

    width = int(manifest.get("image", {}).get("width", 0))
    height = int(manifest.get("image", {}).get("height", 0))
    if width <= 0 or height <= 0:
        first_frame_path = dataset_root / manifest["frames"][0]["frame_path"]
        first = _load_gray(first_frame_path)
        height, width = first.shape
    try:
        calibration = validate_calibration(calibration, image_shape=(height, width))
    except GeometryError as exc:
        result = _error_result(
            batch_id=batch_id,
            buoy_id=buoy_id,
            dataset_path=dataset_root,
            output_dir=output,
            error=exc,
            calibration=raw_calibration,
        )
        write_json(output / "result.json", result)
        return result

    valid_mask = undistort_mask(np.full((height, width), 255, dtype=np.uint8), calibration)
    layout = manifest.get("feature_layout", [])
    model = manifest.get("attitude_model", {})
    fps = float(manifest.get("fps", 1.0))
    frame_records: list[dict[str, Any]] = []
    geometry_control = evaluate_control_points(manifest, calibration)
    first_reproducibility = None

    for index, frame_meta in enumerate(manifest["frames"]):
        frame_path = dataset_root / frame_meta["frame_path"]
        mask_path = dataset_root / frame_meta["glare_mask_path"]
        raw = _load_gray(frame_path)
        raw_mask = _load_gray(mask_path)
        if raw.shape != (height, width) or raw_mask.shape != (height, width):
            raise ValueError(f"frame {index} size mismatch")

        denoised = bilateral_filter(raw)
        corrected, residual = undistort_image(denoised, calibration, return_residual=True)
        mask_corrected = undistort_mask(raw_mask, calibration)
        if index == 0:
            corrected_again, residual_again = undistort_image(denoised, calibration, return_residual=True)
            first_reproducibility = {
                "frame": 0,
                "corrected_pixel_exact": bool(np.array_equal(corrected, corrected_again)),
                "residual_pixel_exact": bool(np.array_equal(residual, residual_again)),
                "corrected_sha256": _frame_sha(corrected),
            }

        stem = f"frame_{index:04d}"
        corrected_path = output / "corrected" / f"{stem}.png"
        denoised_path = output / "denoised" / f"{stem}.png"
        mask_path_out = output / "masks" / f"{stem}.png"
        residual_npy_path = output / "residual" / f"{stem}.npy"
        residual_png_path = output / "residual" / f"{stem}_vis.png"
        overlay_path = output / "overlays" / f"{stem}.png"
        Image.fromarray(corrected, mode="L").save(corrected_path, format="PNG", optimize=False)
        if bool(cfg["artifacts"].get("save_denoised", True)):
            Image.fromarray(denoised, mode="L").save(denoised_path, format="PNG", optimize=False)
        Image.fromarray(mask_corrected, mode="L").save(mask_path_out, format="PNG", optimize=False)
        residual_stats = _save_residual(residual, residual_npy_path, residual_png_path)

        tracking = track_frame(
            corrected,
            mask_corrected,
            valid_mask,
            calibration=calibration,
            feature_layout=layout,
            config=cfg,
            frame_index=index,
        )
        pose = solve_attitude(tracking, calibration, model, frame_index=index)
        _save_overlay(corrected, mask_corrected, tracking, overlay_path)
        tracking_eval = evaluate_frame_geometry(frame_meta, tracking)

        geometry_record = {
            "status": "ok",
            "method": "forward_distortion_to_bilinear_inverse_mapping",
            "corrected_path": str(Path("corrected") / f"{stem}.png"),
            "denoised_path": str(Path("denoised") / f"{stem}.png")
            if bool(cfg["artifacts"].get("save_denoised", True))
            else None,
            "mask_corrected_path": str(Path("masks") / f"{stem}.png"),
            "overlay_path": str(Path("overlays") / f"{stem}.png"),
            "residual_map_path": str(Path("residual") / f"{stem}.npy"),
            "residual_visual_path": str(Path("residual") / f"{stem}_vis.png"),
            "residual_semantics": "per-pixel inverse/forward mapping round-trip error in corrected pixels",
            "residual_stats_px": residual_stats,
            "corrected_sha256": _frame_sha(corrected),
            "control_point_max_error_px": geometry_control["frames"][index]["max_error_px"],
            "within_control_point_tolerance": geometry_control["frames"][index]["pass"],
        }
        if index == 0 and first_reproducibility is not None:
            geometry_record["reproducibility"] = first_reproducibility

        record = {
            "frame": index,
            "time_s": frame_meta.get("time_s", index / fps),
            "source_frame_path": str(frame_path),
            "source_mask_path": str(mask_path),
            "source_frame_sha256": frame_meta.get("frame_sha256"),
            "geometry": geometry_record,
            "tracking_status": tracking["status"],
            "tracking": tracking,
            "tracking_evaluation": tracking_eval,
            "pose": pose,
            "truth_pose": frame_meta["pose"],
            "pose_error": None,
            "trend": None,
        }
        frame_records.append(record)
        print(
            f"[{index + 1:02d}/{len(manifest['frames']):02d}] {batch_id} "
            f"{tracking['status']} conf={tracking['tracking_confidence']:.2f} "
            f"{tracking['reason_code'] or ''}",
            file=sys.stderr,
            flush=True,
        )

    trend_result = analyze_trends(frame_records, fps=fps, config=cfg["trend"])
    for index, label in enumerate(trend_result["frame_labels"]):
        frame_records[index]["trend"] = label

    pose_evaluation = evaluate_pose(
        frame_records,
        tolerance_deg=float(cfg["validation"].get("pose_error_tolerance_deg", 1.0)),
    )
    tracking_evaluation = evaluate_tracking(
        frame_records,
        float(cfg["validation"].get("tracking_error_tolerance_px", 2.0)),
    )
    wrap_handling = build_wrap_records(frame_records, manifest)
    alert_result = evaluate_alerts(frame_records, thresholds=cfg["thresholds"])

    pose_series = []
    for index, record in enumerate(frame_records):
        pose = record.get("pose")
        participation = trend_result["participation"][index]
        trend_series = trend_result["series"]
        pose_series.append(
            {
                "frame": index,
                "time_s": record["time_s"],
                "tracking_status": record["tracking_status"],
                "tracking_reason_code": record["tracking"].get("reason_code"),
                "tracking_confidence": record["tracking"].get("tracking_confidence"),
                "roll_deg": pose.get("roll_deg") if pose else None,
                "pitch_deg": pose.get("pitch_deg") if pose else None,
                "yaw_deg": pose.get("yaw_deg") if pose else None,
                "roll_trend_deg": trend_series["roll_deg"][index],
                "pitch_trend_deg": trend_series["pitch_deg"][index],
                "yaw_trend_deg": trend_series["yaw_deg"][index],
                "truth_pose": record["truth_pose"],
                "pose_error": record.get("pose_error"),
                "trend_label": record["trend"].get("label"),
                "trend_included": participation["trend_included"],
                "interpolated": participation["interpolated"],
                "alert_eligible": participation["alert_eligible"],
            }
        )

    all_frames_retained = len(frame_records) == len(manifest["frames"])
    result = {
        "schema_version": 1,
        "status": "ok",
        "batch_id": batch_id,
        "buoy_id": buoy_id,
        "scenario": scenario,
        "seed": seed,
        "dataset_path": str(dataset_root),
        "artifact_root": str(output),
        "frame_count": len(frame_records),
        "fps": fps,
        "calibration": calibration,
        "processing_config": cfg,
        "geometry": {
            "status": "ok",
            "model": calibration.get("distortion_model", "brown_conrady_radial"),
            "control_point_validation": geometry_control,
            "pixel_reproducible": bool(
                first_reproducibility
                and first_reproducibility["corrected_pixel_exact"]
                and first_reproducibility["residual_pixel_exact"]
            ),
            "reproducibility_check": first_reproducibility,
            "residual_map": "residual/frame_XXXX.npy (float32, one value per corrected pixel)",
        },
        "tracking": tracking_evaluation,
        "pose_statistics": pose_evaluation,
        "wrap_handling": wrap_handling,
        "trend_analysis": trend_result,
        "alerts": alert_result,
        "pose_series": pose_series,
        "frames": frame_records,
        "acceptance": {
            "geometry_control_points_pass": geometry_control["pass"],
            "pixel_reproducible": bool(
                first_reproducibility
                and first_reproducibility["corrected_pixel_exact"]
                and first_reproducibility["residual_pixel_exact"]
            ),
            "tracking_accuracy_pass": tracking_evaluation["pass"],
            "pose_accuracy_pass": pose_evaluation["pass"],
            "all_frames_retained": all_frames_retained,
            "lost_frames_not_substituted": not tracking_evaluation["previous_frame_substitution_used"],
            "yaw_uses_wrapped_statistics": True,
            "trend_available": trend_result["overall"]["label"] != "insufficient",
            "alerts_present": alert_result["alert_count"] > 0,
            "tolerances": {
                "control_point_px": calibration.get("control_point_tolerance_px", 0.5),
                "feature_tracking_px": cfg["validation"].get("tracking_error_tolerance_px", 2.0),
                "pose_deg": cfg["validation"].get("pose_error_tolerance_deg", 1.0),
            },
        },
    }
    result_path = output / "result.json"
    if persist:
        selected_db = Path(db_path) if db_path else Path("var") / "buoy_monitor.sqlite3"
        selected_db.parent.mkdir(parents=True, exist_ok=True)
        with BatchStore(selected_db) as store:
            comparison = store.save(
                result,
                dataset_path=str(manifest_path),
                result_path=str(result_path),
            )
        result["persistence"] = comparison
    else:
        result["persistence"] = {
            "has_previous": False,
            "previous_batch_id": None,
            "current_batch_id": batch_id,
            "trend_changed_frames": [],
            "trend_changed_count": 0,
            "summary": "persistence disabled",
        }
    write_json(result_path, result)
    return result
