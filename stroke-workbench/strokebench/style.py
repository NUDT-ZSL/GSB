"""Style reference set and width/curvature deviation scoring."""

from __future__ import annotations

from typing import Any

import numpy as np

from . import geometry as geo
from .draft import Draft

WIDTH_Z_LIMIT = 3.0
CURVATURE_Z_LIMIT = 3.0
TAIL_FRACTION_LIMIT = 0.5


def stroke_feature_samples(ring_points: Any) -> dict[str, Any]:
    ring = np.asarray(ring_points, dtype=float)
    # Recover the stroke centre spine and paired boundary separation.  The
    # width samples are full stroke thickness (2 * half-width) along the
    # spine; curvature is the physical centre-line curvature (1/pt), which is
    # independent of contour sampling density and of the intentional tip
    # corner of the outline ring.
    spine, half_width = geo.recover_spine_and_width(ring, 64)
    width_samples = 2.0 * half_width
    curv_samples = geo.curvature_samples(spine, closed=False)
    curv_samples = curv_samples[np.isfinite(curv_samples)]
    width_samples = width_samples[np.isfinite(width_samples)]
    return {
        "width_samples_pt": [round(float(v), 4) for v in width_samples],
        "curvature_samples_per_pt": [round(float(v), 5) for v in curv_samples],
        "width_stats": geo.quantile_stats(width_samples),
        "curvature_stats": geo.quantile_stats(curv_samples),
    }


def build_reference_set(draft: Draft, touched_chars: set[str]) -> dict[str, Any]:
    """Extract width/curvature samples from glyphs untouched by any command."""
    members: list[dict[str, Any]] = []
    pool_width: list[float] = []
    pool_curv: list[float] = []
    stroke_width_medians: list[float] = []
    stroke_curv_medians: list[float] = []

    for glyph in draft.glyphs:
        if glyph.char in touched_chars:
            continue
        for stroke in glyph.strokes:
            features = stroke_feature_samples(stroke.all_points())
            member = {
                "char": glyph.char,
                "stroke_id": stroke.stroke_id,
                "stroke_name": stroke.name,
                "kind": stroke.kind,
                "order": stroke.order,
                "contour_range": list(stroke.contour_range),
                "n_points": int(stroke.all_points().shape[0]),
                "width_stats": features["width_stats"],
                "curvature_stats": features["curvature_stats"],
                "width_samples_pt": features["width_samples_pt"],
                "curvature_samples_per_pt": features["curvature_samples_per_pt"],
            }
            members.append(member)
            pool_width.extend(features["width_samples_pt"])
            pool_curv.extend(features["curvature_samples_per_pt"])
            stroke_width_medians.append(features["width_stats"]["median"])
            stroke_curv_medians.append(features["curvature_stats"]["median"])

    pool_w = np.asarray(pool_width, dtype=float)
    pool_c = np.asarray(pool_curv, dtype=float)
    reference = {
        "schema": "style-reference-set/v1",
        "library": draft.library,
        "selection_rule": "same library; glyphs not referenced by any edit instruction",
        "touched_chars": sorted(touched_chars & set(draft.chars)),
        "reference_chars": sorted({m["char"] for m in members}),
        "n_reference_strokes": len(members),
        "n_width_samples": int(pool_w.size),
        "n_curvature_samples": int(pool_c.size),
        "members": members,
        "pool_statistics": {
            "width_pt": geo.quantile_stats(pool_w),
            "curvature_per_pt": geo.quantile_stats(pool_c),
        },
        "stroke_level_medians": {
            "width_median_pt": [round(v, 4) for v in stroke_width_medians],
            "curvature_median_per_pt": [round(v, 5) for v in stroke_curv_medians],
        },
        "thresholds": {
            "width_robust_z_limit": WIDTH_Z_LIMIT,
            "curvature_robust_z_limit": CURVATURE_Z_LIMIT,
            "pool_tail_fraction_limit": TAIL_FRACTION_LIMIT,
            "pool_tail_quantiles": [0.05, 0.95],
        },
    }
    return reference


def evaluate_redrawn_stroke(
    *,
    command_id: str,
    char: str,
    stroke_id: str,
    stroke_name: str,
    redrawn_points: Any,
    reference: dict[str, Any],
) -> dict[str, Any]:
    """Compute width/curvature deviation and out-of-bounds flags."""
    features = stroke_feature_samples(redrawn_points)
    width_stats = features["width_stats"]
    curv_stats = features["curvature_stats"]

    ref_w_medians = reference["stroke_level_medians"]["width_median_pt"]
    ref_c_medians = reference["stroke_level_medians"]["curvature_median_per_pt"]
    width_z = geo.robust_z(width_stats["median"], ref_w_medians)
    curv_z = geo.robust_z(curv_stats["median"], ref_c_medians)

    pool_w = np.asarray(
        [s for m in reference["members"] for s in m["width_samples_pt"]], dtype=float
    )
    pool_c = np.asarray(
        [s for m in reference["members"] for s in m["curvature_samples_per_pt"]], dtype=float
    )
    w_lo, w_hi = np.quantile(pool_w, [0.05, 0.95]) if pool_w.size else (0.0, 1e9)
    c_lo, c_hi = np.quantile(pool_c, [0.05, 0.95]) if pool_c.size else (0.0, 1e9)
    w_samples = np.asarray(features["width_samples_pt"], dtype=float)
    c_samples = np.asarray(features["curvature_samples_per_pt"], dtype=float)
    width_tail_fraction = float(np.mean((w_samples < w_lo) | (w_samples > w_hi))) if w_samples.size else 0.0
    curv_tail_fraction = float(np.mean((c_samples < c_lo) | (c_samples > c_hi))) if c_samples.size else 0.0

    width_oob = bool(abs(width_z) >= WIDTH_Z_LIMIT or width_tail_fraction >= TAIL_FRACTION_LIMIT)
    curvature_oob = bool(abs(curv_z) >= CURVATURE_Z_LIMIT or curv_tail_fraction >= TAIL_FRACTION_LIMIT)

    anomaly_types: list[str] = []
    if width_oob:
        anomaly_types.append("width")
    if curvature_oob:
        anomaly_types.append("curvature")

    deviation_score = max(abs(width_z), abs(curv_z))
    return {
        "command_id": command_id,
        "char": char,
        "stroke_id": stroke_id,
        "stroke_name": stroke_name,
        "width": {
            "redrawn_stats": width_stats,
            "reference_stroke_median_center_pt": round(float(np.median(ref_w_medians)), 4) if ref_w_medians else 0.0,
            "robust_z": round(width_z, 4),
            "pool_q05_pt": round(float(w_lo), 4),
            "pool_q95_pt": round(float(w_hi), 4),
            "tail_fraction_outside_q05_q95": round(width_tail_fraction, 4),
            "out_of_bounds": width_oob,
        },
        "curvature": {
            "redrawn_stats": curv_stats,
            "reference_stroke_median_center_per_pt": round(float(np.median(ref_c_medians)), 5) if ref_c_medians else 0.0,
            "robust_z": round(curv_z, 4),
            "pool_q05_per_pt": round(float(c_lo), 5),
            "pool_q95_per_pt": round(float(c_hi), 5),
            "tail_fraction_outside_q05_q95": round(curv_tail_fraction, 4),
            "out_of_bounds": curvature_oob,
        },
        "deviation_score": round(deviation_score, 4),
        "anomaly_types": anomaly_types,
        "is_anomaly": bool(anomaly_types),
    }


def build_anomaly_list(evaluations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    anomalies = [dict(ev) for ev in evaluations if ev["is_anomaly"]]
    anomalies.sort(key=lambda ev: ev["deviation_score"], reverse=True)
    for rank, record in enumerate(anomalies, start=1):
        record["rank"] = rank
    return anomalies
