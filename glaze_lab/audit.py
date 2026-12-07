"""Independent histogram audit.

The audit does not reuse the generation-side reference statistics or any
latent-derived colour values. It reads both PNG files again and performs its
own RGB-to-hue quantisation independently.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .storage import Database
from .textutil import canonical_json, sha256_bytes, sha256_file, sha256_json, write_json


def _independent_histogram(path: str | Path, bins: int) -> np.ndarray:
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.float64).copy()
    values = rgb / 255.0
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    maximum = values.max(axis=2)
    minimum = values.min(axis=2)
    delta = maximum - minimum
    hue = np.zeros_like(maximum)
    nonzero = delta > 1e-12
    red_max = nonzero & (maximum == red)
    green_max = nonzero & (maximum == green) & ~red_max
    blue_max = nonzero & (maximum == blue) & ~red_max & ~green_max
    hue[red_max] = ((green[red_max] - blue[red_max]) / delta[red_max]) % 6.0
    hue[green_max] = (blue[green_max] - red[green_max]) / delta[green_max] + 2.0
    hue[blue_max] = (red[blue_max] - green[blue_max]) / delta[blue_max] + 4.0
    hue = hue * 60.0
    saturation = np.zeros_like(maximum)
    saturation[maximum > 1e-12] = delta[maximum > 1e-12] / maximum[maximum > 1e-12]
    value = maximum
    weights = 0.05 + 0.95 * saturation * value
    indices = np.floor((hue % 360.0) * bins / 360.0).astype(np.int64)
    indices = np.clip(indices, 0, bins - 1)
    histogram = np.bincount(indices.ravel(), weights=weights.ravel(), minlength=bins)
    total = float(histogram.sum())
    if total <= 0:
        return np.full(bins, 1.0 / bins, dtype=np.float64)
    return histogram / total


def _dominant_hue(histogram: np.ndarray) -> float:
    bins = len(histogram)
    centers = (np.arange(bins) + 0.5) * 360.0 / bins
    radians = np.deg2rad(centers)
    x = float(np.sum(histogram * np.cos(radians)))
    y = float(np.sum(histogram * np.sin(radians)))
    return float(np.rad2deg(np.arctan2(y, x))) % 360.0


def _hue_distance(first: float, second: float) -> float:
    difference = abs(first - second) % 360.0
    difference = min(difference, 360.0 - difference)
    return difference / 180.0


def _audit_pair(
    generated_path: Path,
    reference_path: Path,
    *,
    bins: int,
    histogram_weight: float,
    dominant_hue_weight: float,
) -> dict[str, float]:
    generated = _independent_histogram(generated_path, bins)
    reference = _independent_histogram(reference_path, bins)
    total_variation = 0.5 * float(np.abs(generated - reference).sum())
    hue_distance = _hue_distance(
        _dominant_hue(generated),
        _dominant_hue(reference),
    )
    fidelity = histogram_weight * total_variation + dominant_hue_weight * hue_distance
    return {
        "histogram_total_variation": total_variation,
        "dominant_hue_distance": hue_distance,
        "fidelity_score": fidelity,
        "generated_dominant_hue_deg": _dominant_hue(generated),
        "reference_dominant_hue_deg": _dominant_hue(reference),
    }


def _canonical_provenance_sha(provenance: list[dict[str, Any]]) -> str:
    payload = [
        {
            "component": item["component"],
            "value": item["value"],
            "source_type": item["source_type"],
            "source_id": item["source_id"],
            "missing": bool(item["missing"]),
            "invalid": bool(item["invalid"]),
            "trusted": bool(item["trusted"]),
            "reference_id": item["reference_id"],
            "frame_ids": item["frame_ids"],
            "detail": item["detail"],
        }
        for item in provenance
    ]
    return sha256_json(payload)


def audit_output(
    db_path: str | Path,
    report_path: str | Path | None = None,
    *,
    tolerance: float = 5e-4,
) -> dict[str, Any]:
    db_file = Path(db_path).resolve()
    db = Database(db_file)
    latest_run = db.latest_run()
    params = json.loads(latest_run["params_json"]) if latest_run else {}
    bins = int(params.get("hue_bins", 12))
    histogram_weight = float(params.get("histogram_weight", 0.72))
    dominant_hue_weight = float(params.get("dominant_hue_weight", 0.28))
    rows = db.get_frames()
    frame_audits = []
    max_error = 0.0
    all_match = True
    for row in rows:
        generated_path = db_file.parent / row["image_path"]
        reference = db.get_reference(row["reference_id"])
        if reference is None:
            raise ValueError(f"SQLite 中缺少参考片记录 {row['reference_id']}")
        reference_path = Path(reference["file_path"])
        independent = _audit_pair(
            generated_path,
            reference_path,
            bins=bins,
            histogram_weight=histogram_weight,
            dominant_hue_weight=dominant_hue_weight,
        )
        errors = {
            "histogram_total_variation": abs(
                independent["histogram_total_variation"] - float(row["histogram_tv"])
            ),
            "dominant_hue_distance": abs(
                independent["dominant_hue_distance"]
                - float(row["dominant_hue_distance"])
            ),
            "fidelity_score": abs(
                independent["fidelity_score"] - float(row["fidelity_score"])
            ),
        }
        frame_error = max(errors.values())
        max_error = max(max_error, frame_error)
        image_sha_ok = sha256_file(generated_path) == row["image_sha256"]
        with Image.open(generated_path) as image:
            rgb = np.asarray(image.convert("RGB"), dtype=np.uint8).copy()
        pixel_sha = sha256_bytes(np.ascontiguousarray(rgb).tobytes())
        pixel_sha_ok = pixel_sha == row["pixel_sha256"]
        provenance = db.get_provenance(row["frame_id"])
        provenance_sha = _canonical_provenance_sha(provenance)
        provenance_ok = provenance_sha == row["provenance_sha256"]
        metrics_match = frame_error <= tolerance
        all_match = all_match and metrics_match and image_sha_ok and pixel_sha_ok and provenance_ok
        frame_audits.append(
            {
                "frame_id": row["frame_id"],
                "recipe_id": row["recipe_id"],
                "reported": {
                    "histogram_total_variation": float(row["histogram_tv"]),
                    "dominant_hue_distance": float(row["dominant_hue_distance"]),
                    "fidelity_score": float(row["fidelity_score"]),
                },
                "independent_recomputation": independent,
                "absolute_errors": errors,
                "metrics_match": metrics_match,
                "image_sha256_match": image_sha_ok,
                "pixel_sha256_match": pixel_sha_ok,
                "provenance_sha256_match": provenance_ok,
                "tolerance": tolerance,
            }
        )
    report = {
        "db_path": str(db_file),
        "frame_count": len(rows),
        "hue_bins": bins,
        "histogram_weight": histogram_weight,
        "dominant_hue_weight": dominant_hue_weight,
        "max_absolute_metric_error": max_error,
        "tolerance": tolerance,
        "all_match": all_match,
        "frames": frame_audits,
    }
    destination = (
        Path(report_path).resolve()
        if report_path is not None
        else db_file.parent / "audit_report.json"
    )
    write_json(destination, report)
    db.close()
    return report
