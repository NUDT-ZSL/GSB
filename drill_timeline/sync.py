"""Camera-to-reference clock fitting."""

from __future__ import annotations

from typing import Any

import numpy as np

from .audio import DetectedCue, detect_cues, match_cues
from .io import AudioTrack, CameraRecord, Project


def _weighted_fit(
    x: np.ndarray, y: np.ndarray, weights: np.ndarray
) -> tuple[float, float, np.ndarray]:
    mean_x = float(np.sum(weights * x) / np.sum(weights))
    mean_y = float(np.sum(weights * y) / np.sum(weights))
    centered = x - mean_x
    denominator = float(np.sum(weights * centered * centered))
    if denominator <= 1e-15:
        return 1.0, float(mean_y - mean_x), y - (mean_y + (x - mean_x))
    rate = float(np.sum(weights * centered * (y - mean_y)) / denominator)
    intercept = float(mean_y - rate * mean_x)
    residual = y - (intercept + rate * x)
    return rate, intercept, residual


def fit_clock(
    pairs: list[dict[str, Any]],
) -> tuple[dict[str, float] | None, list[dict[str, Any]]]:
    """Fit common = intercept + rate * camera-local time."""

    if not pairs:
        return None, []
    x = np.asarray([pair["camera_time_s"] for pair in pairs], dtype=np.float64)
    y = np.asarray([pair["reference_time_s"] for pair in pairs], dtype=np.float64)
    correlations = np.asarray(
        [max(0.02, float(pair.get("correlation", 0.0))) for pair in pairs],
        dtype=np.float64,
    )
    weights = np.clip(correlations, 0.02, 1.0)
    if x.size == 1:
        rate = 1.0
        intercept = float(y[0] - x[0])
        residual = np.asarray([0.0])
        return (
            {
                "intercept_s": intercept,
                "rate_ratio": rate,
                "residual_rms_s": 0.0,
                "residual_max_s": 0.0,
                "residual_rms_ms": 0.0,
                "residual_max_ms": 0.0,
            },
            [
                {
                    **pair,
                    "predicted_common_s": round(float(intercept + rate * pair["camera_time_s"]), 6),
                    "residual_s": 0.0,
                    "segment_clock_offset_s": round(
                        float(pair["reference_time_s"] - rate * pair["camera_time_s"]),
                        6,
                    ),
                    "inlier": True,
                }
                for pair in pairs
            ],
        )

    rate, intercept, residual = _weighted_fit(x, y, weights)
    inlier = np.ones(x.size, dtype=bool)
    if x.size >= 4:
        for _ in range(2):
            current = residual[inlier]
            median = float(np.median(current))
            mad = float(np.median(np.abs(current - median)))
            threshold = max(0.08, 4.0 * 1.4826 * mad)
            next_inlier = np.abs(residual) <= threshold
            if np.count_nonzero(next_inlier) >= 3 and not np.array_equal(next_inlier, inlier):
                inlier = next_inlier
                rate, intercept, residual = _weighted_fit(
                    x[inlier], y[inlier], weights[inlier]
                )
            else:
                break
    enriched: list[dict[str, Any]] = []
    for index, pair in enumerate(pairs):
        predicted = intercept + rate * x[index]
        enriched.append(
            {
                **pair,
                "predicted_common_s": round(float(predicted), 6),
                "residual_s": round(float(y[index] - predicted), 6),
                "segment_clock_offset_s": round(
                    float(y[index] - rate * x[index]), 6
                ),
                "inlier": bool(inlier[index]),
            }
        )
    inlier_residual = residual[inlier]
    return (
        {
            "intercept_s": float(intercept),
            "rate_ratio": float(rate),
            "residual_rms_s": float(np.sqrt(np.mean(inlier_residual**2))),
            "residual_max_s": float(np.max(np.abs(inlier_residual))),
            "residual_rms_ms": float(np.sqrt(np.mean(inlier_residual**2)) * 1000.0),
            "residual_max_ms": float(np.max(np.abs(inlier_residual)) * 1000.0),
            "inlier_count": int(np.count_nonzero(inlier)),
        },
        enriched,
    )


def fit_all_clocks(
    project: Project,
    reference_cues: list[DetectedCue] | None = None,
) -> dict[str, Any]:
    if reference_cues is None:
        reference_cues = detect_cues(project.reference_audio)
    reference_id = str(
        project.manifest.get("session", {}).get("reference_recorder_id", "body_recorder")
    )
    reference_report = {
        "camera_id": reference_id,
        "role": "reference_recorder",
        "status": "ok",
        "low_confidence": False,
        "intercept_s": 0.0,
        "offset_s": 0.0,
        "rate_ratio": 1.0,
        "residual_rms_s": 0.0,
        "residual_max_s": 0.0,
        "residual_rms_ms": 0.0,
        "residual_max_ms": 0.0,
        "marker_count": len(reference_cues),
        "inlier_count": len(reference_cues),
        "correlation_mean": 1.0 if reference_cues else 0.0,
        "reference_id": reference_id,
        "fit_points": [
            {
                "reference_time_s": round(cue.time_s, 6),
                "camera_time_s": round(cue.time_s, 6),
                "predicted_common_s": round(cue.time_s, 6),
                "residual_s": 0.0,
                "correlation": 1.0,
                "kind": cue.kind,
                "frequency_hz": round(cue.frequency_hz, 2),
            }
            for cue in reference_cues
        ],
    }

    camera_reports: list[dict[str, Any]] = []
    cue_reports: dict[str, list[dict[str, Any]]] = {reference_id: []}
    for camera in project.cameras:
        camera_cues = detect_cues(camera.audio)
        pairs = match_cues(
            reference_cues,
            camera_cues,
            project.reference_audio,
            camera.audio,
        )
        fit, fit_points = fit_clock(pairs)
        correlations = [float(item.get("correlation", 0.0)) for item in pairs]
        correlation_mean = float(np.mean(correlations)) if correlations else 0.0
        marker_count = len(pairs)
        low_reasons: list[str] = []
        if marker_count < 4:
            low_reasons.append("同步标记少于 4 个")
        if correlation_mean < 0.22:
            low_reasons.append("片段互相关平均不足 0.22")
        if fit is not None and fit["residual_rms_s"] > 0.045:
            low_reasons.append("拟合残差 RMS 超过 45 ms")
        if fit is not None and abs(fit["rate_ratio"] - 1.0) > 0.02:
            low_reasons.append("速率比偏离 1 超过 2%")
        low_confidence = bool(low_reasons) or fit is None
        report = {
            "camera_id": camera.camera_id,
            "role": camera.config.get("role", "unknown"),
            "status": "low_confidence" if low_confidence else "ok",
            "low_confidence": low_confidence,
            "low_confidence_reasons": low_reasons,
            "reference_id": reference_id,
            "marker_count": marker_count,
            "detected_marker_count": len(camera_cues),
            "correlation_mean": round(correlation_mean, 6),
            "inlier_count": int(fit.get("inlier_count", marker_count)) if fit else 0,
            "intercept_s": round(float(fit["intercept_s"]), 9) if fit else None,
            "offset_s": round(float(fit["intercept_s"]), 9) if fit else None,
            "rate_ratio": round(float(fit["rate_ratio"]), 9) if fit else None,
            "residual_rms_s": round(float(fit["residual_rms_s"]), 6) if fit else None,
            "residual_max_s": round(float(fit["residual_max_s"]), 6) if fit else None,
            "residual_rms_ms": round(float(fit["residual_rms_ms"]), 3) if fit else None,
            "residual_max_ms": round(float(fit["residual_max_ms"]), 3) if fit else None,
            "usable_for_timeline": fit is not None,
            "fit_points": [
                {
                    key: (
                        round(value, 6)
                        if isinstance(value, float)
                        else value
                    )
                    for key, value in point.items()
                }
                for point in fit_points
            ],
        }
        camera_reports.append(report)
        cue_reports[camera.camera_id] = report["fit_points"]

    return {
        "reference": reference_report,
        "cameras": camera_reports,
        "reference_cues": [cue.to_dict() for cue in reference_cues],
        "camera_cues": cue_reports,
    }


def fit_by_id(clock_report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(report["camera_id"]): report
        for report in clock_report.get("cameras", [])
    }


def map_local_to_common(local_time_s: float, fit: dict[str, Any]) -> float:
    return float(fit["intercept_s"]) + float(fit["rate_ratio"]) * float(local_time_s)


def map_common_to_local(common_time_s: float, fit: dict[str, Any]) -> float:
    rate = float(fit["rate_ratio"])
    if abs(rate) < 1e-12:
        raise ValueError("clock rate ratio is zero")
    return (float(common_time_s) - float(fit["intercept_s"])) / rate

