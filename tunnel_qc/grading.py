"""Inspection grading from frozen seam measurements."""

from __future__ import annotations

from typing import Any

import numpy as np

from .validation import column_to_mileage, mileage_label


RAW_MEASUREMENT_KEYS = (
    "segment_id", "seam_id", "x_column", "y_start", "y_end",
    "displacement_px", "subpixel_displacement_px", "displacement_confidence",
    "brightness_delta_luma", "brightness_confidence", "hf_balance_ratio",
    "left_shift_px", "right_shift_px", "cause",
)


def _criterion(value: float, watch: float, rework: float, confidence: float,
               min_confidence: float, name: str) -> dict[str, Any]:
    if confidence < min_confidence:
        return {"criterion": name, "tier": "low_confidence", "severity": 0.0,
                "value": value, "confidence": confidence,
                "watch": watch, "rework": rework}
    magnitude = abs(value)
    if magnitude >= rework - 0.05:
        severity = magnitude / max(rework, 1e-9)
        return {"criterion": name, "tier": "rework", "severity": float(severity),
                "value": value, "confidence": confidence,
                "watch": watch, "rework": rework}
    if magnitude >= watch - 0.05:
        severity = magnitude / max(rework, 1e-9)
        return {"criterion": name, "tier": "observe", "severity": float(severity),
                "value": value, "confidence": confidence,
                "watch": watch, "rework": rework}
    return {"criterion": name, "tier": "pass", "severity": 0.0,
            "value": value, "confidence": confidence,
            "watch": watch, "rework": rework}


def grade_measurement(measurement: dict[str, Any], cfg: dict[str, Any],
                      dataset: Any = None) -> dict[str, Any]:
    g = cfg["grading"]
    criteria: list[dict[str, Any]] = []

    disp = _criterion(float(measurement["subpixel_displacement_px"]),
                      float(g["displacement_watch_px"]),
                      float(g["displacement_rework_px"]),
                      float(measurement["displacement_confidence"]),
                      float(g["displacement_min_confidence"]), "displacement")
    brightness = _criterion(float(measurement["brightness_delta_luma"]),
                            float(g["brightness_watch_luma"]),
                            float(g["brightness_rework_luma"]),
                            float(measurement["brightness_confidence"]),
                            float(g["brightness_min_confidence"]), "brightness")
    hf = float(measurement["hf_balance_ratio"])
    blur_tier = "pass"
    blur_severity = 0.0
    if hf <= float(g["blur_hf_rework"]):
        blur_tier = "rework"
        blur_severity = float(min(4.0, float(g["blur_hf_rework"]) / max(hf, 1e-9)))
    elif hf <= float(g["blur_hf_watch"]):
        blur_tier = "observe"
        blur_severity = float((float(g["blur_hf_watch"]) - hf)
                              / max(1e-9, float(g["blur_hf_watch"]) - float(g["blur_hf_rework"])))
    criteria.append({"criterion": "blur", "tier": blur_tier, "severity": blur_severity,
                     "value": hf, "confidence": float(min(1.0, max(0.0, (1.0 - hf) / 0.5)))})
    criteria.append(disp)
    criteria.append(brightness)

    tiers = [c["tier"] for c in criteria]
    if "rework" in tiers:
        grade = "rework"
    elif "observe" in tiers:
        grade = "observe"
    else:
        grade = "pass"

    reason_codes: list[str] = []
    reasons_zh: list[str] = []
    if disp["tier"] in ("rework", "observe"):
        reason_codes.append(f"displacement_{disp['tier']}")
        reasons_zh.append(
            f"法向错位 {measurement['subpixel_displacement_px']:.2f}px"
            f"（置信度 {measurement['displacement_confidence']:.2f}）"
        )
    if brightness["tier"] in ("rework", "observe"):
        reason_codes.append(f"brightness_{brightness['tier']}")
        reasons_zh.append(
            f"缝两侧亮度阶跃 {measurement['brightness_delta_luma']:.2f}"
            f"（置信度 {measurement['brightness_confidence']:.2f}）"
        )
    if blur_tier in ("rework", "observe"):
        reason_codes.append(f"blur_{blur_tier}")
        reasons_zh.append(f"高频能量比 {hf:.2f}，纹理发虚")
    if not reasons_zh:
        reasons_zh.append("位移、亮度阶跃与高频能量均在阈值内")
    if any(c["tier"] == "low_confidence" and abs(float(c["value"])) >= float(c["watch"])
           for c in criteria):
        reason_codes.append("confidence_below_gate")
        reasons_zh.append("部分测量置信度低于门限，未升级分档")

    weights = g["score_weights"]
    priority_score = float(100.0 * max(
        disp["severity"] * float(weights["displacement"]),
        brightness["severity"] * float(weights["brightness"]),
        blur_severity * float(weights["blur"]),
    ))
    x = int(measurement["x_column"])
    mileage = round(float(column_to_mileage(dataset, x)), 3) if dataset is not None else float(x)
    return {
        **measurement,
        "grade": grade,
        "reason_codes": reason_codes,
        "reasons_zh": reasons_zh,
        "criteria": criteria,
        "priority_score": priority_score,
        "mileage_m": mileage,
        "mileage_label": mileage_label(mileage),
    }


def grade_measurements(measurements: list[dict[str, Any]], cfg: dict[str, Any],
                       dataset: Any = None) -> list[dict[str, Any]]:
    """Return graded copies; the original raw measurement dicts are untouched."""
    graded = [grade_measurement(m, cfg, dataset) for m in measurements]
    graded.sort(key=lambda r: (int(r["x_column"]), int(r["y_start"]), r["segment_id"]))
    return graded


def priority_list(graded: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order rework first, then observe, by severity and chainage."""
    active = [g for g in graded if g["grade"] != "pass"]
    active.sort(key=lambda r: (
        0 if r["grade"] == "rework" else 1,
        -round(float(r["priority_score"]), 0),
        int(r["x_column"]),
        int(r["y_start"]),
        r["segment_id"],
    ))
    out: list[dict[str, Any]] = []
    for rank, row in enumerate(active, start=1):
        out.append({
            "priority_rank": rank,
            "grade": row["grade"],
            "priority_score": row["priority_score"],
            "seam_id": row["seam_id"],
            "segment_id": row["segment_id"],
            "mileage_label": row["mileage_label"],
            "mileage_m": row["mileage_m"],
            "x_column": row["x_column"],
            "y_start": row["y_start"],
            "y_end": row["y_end"],
            "displacement_px": row["displacement_px"],
            "subpixel_displacement_px": row["subpixel_displacement_px"],
            "displacement_confidence": row["displacement_confidence"],
            "brightness_delta_luma": row["brightness_delta_luma"],
            "brightness_confidence": row["brightness_confidence"],
            "hf_balance_ratio": row["hf_balance_ratio"],
            "cause": row["cause"],
            "primary_frame": row.get("primary_frame"),
            "secondary_frame": row.get("secondary_frame"),
            "reasons_zh": row["reasons_zh"],
        })
    return out
