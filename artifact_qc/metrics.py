from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PIL import Image

from .io_utils import array_sha256, read_json, sha256_file


BAND_ORDER = ("under", "normal", "over")
METRIC_ARRAY_NAMES = (
    "laplacian_energy",
    "brightness_deviation",
    "sharpness_component",
    "exposure_suitability_component",
    "pixel_risk_score",
)


DEFAULT_CONFIG: dict[str, Any] = {
    "target_mid_luminance": 0.5,
    "laplacian_window": 5,
    "sharpness_reference_energy": 0.0038,
    "sharpness_discernible_threshold": 0.32,
    "exposure_suitability_threshold": 0.5,
    "pixel_exposure_deviation_threshold": 0.72,
    "clip_low_luminance": 0.035,
    "clip_high_luminance": 0.965,
    "histogram_bins": 64,
    "histogram_mid_weight": 0.58,
    "histogram_clip_weight": 0.42,
    "score_weights": {"sharpness": 0.45, "exposure": 0.55},
    "recommendation": {
        "exposure_direction_margin": 0.08,
        "minimum_exposure_step_ev": 0.33,
        "expose_up_band": "normal",
        "expose_down_band": "under",
        "focus_adjustment": "改善对焦、增加低角度侧光并缩短单次采集间隔",
        "expose_up_adjustment": "提高曝光档并增加柔和侧向补光，避免暗部继续压死",
        "expose_down_adjustment": "降低曝光档并压低高光，保留印泥边缘层次",
        "both_adjustment": "降低曝光的同时改善对焦与局部侧光，分块补拍边角",
    },
}


def _merge_defaults(value: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key, default in defaults.items():
        if key not in value:
            merged[key] = default
            continue
        candidate = value[key]
        if isinstance(default, Mapping):
            if not isinstance(candidate, Mapping):
                raise ValueError(f"threshold field {key!r} must be an object")
            merged[key] = _merge_defaults(candidate, default)
        else:
            merged[key] = candidate
    for key, candidate in value.items():
        if key not in merged:
            merged[key] = candidate
    return merged


def load_thresholds(path: Path) -> dict[str, Any]:
    raw = read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("threshold configuration must be a JSON object")
    config = _merge_defaults(raw, DEFAULT_CONFIG)
    config["sharpness_reference_energy"] = float(config["sharpness_reference_energy"])
    config["sharpness_discernible_threshold"] = float(
        config["sharpness_discernible_threshold"]
    )
    config["exposure_suitability_threshold"] = float(
        config["exposure_suitability_threshold"]
    )
    config["pixel_exposure_deviation_threshold"] = float(
        config["pixel_exposure_deviation_threshold"]
    )
    config["target_mid_luminance"] = float(config["target_mid_luminance"])
    config["laplacian_window"] = int(config["laplacian_window"])
    config["histogram_bins"] = int(config["histogram_bins"])
    config["clip_low_luminance"] = float(config["clip_low_luminance"])
    config["clip_high_luminance"] = float(config["clip_high_luminance"])
    config["histogram_mid_weight"] = float(config["histogram_mid_weight"])
    config["histogram_clip_weight"] = float(config["histogram_clip_weight"])
    weights = config["score_weights"]
    config["score_weights"] = {
        "sharpness": float(weights["sharpness"]),
        "exposure": float(weights["exposure"]),
    }
    total_weight = (
        config["score_weights"]["sharpness"] + config["score_weights"]["exposure"]
    )
    if total_weight <= 0:
        raise ValueError("score weights must have a positive sum")
    config["score_weights"]["sharpness"] /= total_weight
    config["score_weights"]["exposure"] /= total_weight
    config["recommendation"]["exposure_direction_margin"] = float(
        config["recommendation"]["exposure_direction_margin"]
    )
    config["recommendation"]["minimum_exposure_step_ev"] = float(
        config["recommendation"]["minimum_exposure_step_ev"]
    )
    if not 0.0 <= config["sharpness_discernible_threshold"] <= 1.0:
        raise ValueError("sharpness_discernible_threshold must be in [0, 1]")
    if not 0.0 <= config["exposure_suitability_threshold"] <= 1.0:
        raise ValueError("exposure_suitability_threshold must be in [0, 1]")
    if config["laplacian_window"] < 1 or config["laplacian_window"] % 2 == 0:
        raise ValueError("laplacian_window must be a positive odd integer")
    if config["histogram_bins"] < 2:
        raise ValueError("histogram_bins must be at least 2")
    return config


def config_with_threshold_delta(
    config: dict[str, Any],
    delta: float,
) -> dict[str, Any]:
    updated = _merge_defaults(config, DEFAULT_CONFIG)
    updated["exposure_suitability_threshold"] = round(
        float(
            np.clip(
                config["exposure_suitability_threshold"] + delta, 0.0, 1.0
            )
        ),
        6,
    )
    return updated


def config_fingerprint(config: Mapping[str, Any]) -> str:
    import json
    import hashlib

    payload = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _box_filter(array: np.ndarray, window: int) -> np.ndarray:
    radius = window // 2
    padded = np.pad(array, radius, mode="reflect")
    rows, columns = array.shape
    window_span = 2 * radius + 1
    summed = np.zeros((rows, columns), dtype=np.float64)
    for offset_y in range(window_span):
        for offset_x in range(window_span):
            summed += padded[
                offset_y : offset_y + rows,
                offset_x : offset_x + columns,
            ]
    return summed / float(window_span * window_span)


def laplacian_map(image: np.ndarray) -> np.ndarray:
    padded = np.pad(image, 1, mode="reflect")
    center = padded[1:-1, 1:-1]
    return (
        padded[:-2, 1:-1]
        + padded[2:, 1:-1]
        + padded[1:-1, :-2]
        + padded[1:-1, 2:]
        - 4.0 * center
    )


def compute_frame_metric_maps(
    image: np.ndarray,
    config: Mapping[str, Any],
) -> dict[str, np.ndarray]:
    luminance = np.asarray(image, dtype=np.float64)
    target = float(config["target_mid_luminance"])
    half_range = max(target, 1.0 - target, 1e-9)
    laplacian = laplacian_map(luminance)
    energy = _box_filter(laplacian * laplacian, int(config["laplacian_window"]))
    brightness_deviation = np.abs(luminance - target) / half_range
    sharpness = np.clip(
        energy / max(float(config["sharpness_reference_energy"]), 1e-12),
        0.0,
        1.0,
    )
    exposure_suitability = np.clip(1.0 - brightness_deviation, 0.0, 1.0)
    weights = config["score_weights"]
    combined_suitability = (
        float(weights["sharpness"]) * sharpness
        + float(weights["exposure"]) * exposure_suitability
    )
    risk = np.clip(1.0 - combined_suitability, 0.0, 1.0)
    return {
        "laplacian_energy": energy,
        "brightness_deviation": brightness_deviation,
        "sharpness_component": sharpness,
        "exposure_suitability_component": exposure_suitability,
        "pixel_risk_score": risk,
    }


def _weighted_median(centers: np.ndarray, counts: np.ndarray) -> float:
    total = float(counts.sum())
    if total <= 0:
        return float("nan")
    cumulative = np.cumsum(counts)
    index = int(np.searchsorted(cumulative, total * 0.5, side="left"))
    index = min(index, len(centers) - 1)
    return float(centers[index])


def histogram_metrics(
    luminance: np.ndarray,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    bins = int(config["histogram_bins"])
    counts, edges = np.histogram(luminance, bins=bins, range=(0.0, 1.0))
    centers = (edges[:-1] + edges[1:]) / 2.0
    median = _weighted_median(centers, counts)
    target = float(config["target_mid_luminance"])
    half_range = max(target, 1.0 - target, 1e-9)
    median_deviation = abs(median - target) / half_range
    low_clip_fraction = float(np.mean(luminance <= float(config["clip_low_luminance"])))
    high_clip_fraction = float(
        np.mean(luminance >= float(config["clip_high_luminance"]))
    )
    clip_fraction = max(low_clip_fraction, high_clip_fraction)
    histogram_deviation = min(
        1.0,
        float(config["histogram_mid_weight"]) * median_deviation
        + float(config["histogram_clip_weight"]) * clip_fraction,
    )
    return {
        "bin_edges": [float(value) for value in edges],
        "counts": [int(value) for value in counts],
        "median": float(median),
        "median_deviation": float(median_deviation),
        "low_clip_fraction": low_clip_fraction,
        "high_clip_fraction": high_clip_fraction,
        "clip_fraction": clip_fraction,
        "histogram_deviation": float(histogram_deviation),
    }


def analyze_region_band(
    metric_maps: Mapping[str, np.ndarray],
    luminance: np.ndarray,
    mask: np.ndarray,
    config: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    selected = mask.astype(bool)
    if not selected.any():
        raise ValueError("region mask contains no selected pixels")
    if luminance.shape != mask.shape:
        raise ValueError("region luminance and mask shapes differ")

    pixel_exposure_deviation = np.abs(
        luminance - float(config["target_mid_luminance"])
    ) / max(float(config["target_mid_luminance"]), 1.0 - float(config["target_mid_luminance"]), 1e-9)
    sharpness_score = float(metric_maps["sharpness_component"][selected].mean())
    exposure_suitability_score = float(
        metric_maps["exposure_suitability_component"][selected].mean()
    )
    pixel_risk_mean = float(metric_maps["pixel_risk_score"][selected].mean())
    pixel_deviation_mean = float(pixel_exposure_deviation[selected].mean())
    hist = histogram_metrics(luminance[selected], config)
    exposure_deviation = max(
        float(hist["histogram_deviation"]),
        pixel_deviation_mean,
    )
    threshold = float(config["exposure_suitability_threshold"])
    over_limit = exposure_deviation > threshold
    coverage_ratio = float(
        np.mean(
            pixel_exposure_deviation[selected]
            > float(config["pixel_exposure_deviation_threshold"])
        )
    )
    row = {
        "sharpness_score": sharpness_score,
        "exposure_suitability_score": exposure_suitability_score,
        "exposure_deviation": float(exposure_deviation),
        "histogram_deviation": float(hist["histogram_deviation"]),
        "histogram_median": float(hist["median"]),
        "histogram_median_deviation": float(hist["median_deviation"]),
        "low_clip_fraction": float(hist["low_clip_fraction"]),
        "high_clip_fraction": float(hist["high_clip_fraction"]),
        "pixel_exposure_deviation_mean": pixel_deviation_mean,
        "pixel_risk_mean": pixel_risk_mean,
        "over_limit": bool(over_limit),
        "exceedance": float(max(0.0, exposure_deviation - threshold)),
        "coverage_ratio": coverage_ratio,
        "pixel_coverage_threshold": float(
            config["pixel_exposure_deviation_threshold"]
        ),
        "region_exposure_threshold": threshold,
        "histogram": {
            "bin_edges": hist["bin_edges"],
            "counts": hist["counts"],
        },
    }
    arrays = {name: np.asarray(metric_maps[name], dtype=np.float64) for name in METRIC_ARRAY_NAMES}
    if any(array.shape != mask.shape for array in arrays.values()):
        raise ValueError("region metric map shapes must match the region mask")
    arrays["pixel_exposure_deviation"] = pixel_exposure_deviation.astype(np.float64)
    return row, arrays


def crop_region(
    full: np.ndarray,
    bbox: list[int] | tuple[int, int, int, int],
) -> np.ndarray:
    x, y, width, height = (int(value) for value in bbox)
    return full[y : y + height, x : x + width]


def load_image(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        array = np.asarray(image.convert("L"), dtype=np.uint8)
    return array.astype(np.float64) / 255.0


def load_mask(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        array = np.asarray(image.convert("L"), dtype=np.uint8)
    return array >= 128


def load_session_bundle(
    session_dir: Path,
    frame_overrides: Mapping[str, np.ndarray] | None = None,
) -> dict[str, Any]:
    manifest_path = session_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"session manifest not found: {manifest_path}")
    manifest = read_json(manifest_path)
    exposures = {item["band"]: item for item in manifest["exposures"]}
    images: dict[str, np.ndarray] = {}
    image_sources: dict[str, dict[str, Any]] = {}
    for band in BAND_ORDER:
        exposure = exposures[band]
        relative = exposure["file"]
        path = session_dir / relative
        if frame_overrides and band in frame_overrides:
            source = np.asarray(frame_overrides[band])
            if source.dtype == np.uint8:
                image = source.astype(np.float64) / 255.0
                source_hash = array_sha256(source)
            else:
                image = np.clip(source.astype(np.float64), 0.0, 1.0)
                source_hash = array_sha256(np.rint(image * 255.0).astype(np.uint8))
            image_sources[band] = {
                "path": "<frame-override>",
                "sha256": source_hash,
                "overridden": True,
            }
        else:
            image = load_image(path)
            image_sources[band] = {
                "path": relative,
                "sha256": sha256_file(path),
                "overridden": False,
            }
        expected_size = (
            int(manifest["image_size"]["height"]),
            int(manifest["image_size"]["width"]),
        )
        if image.shape != expected_size:
            raise ValueError(
                f"{band} frame shape {image.shape} does not match manifest {expected_size}"
            )
        images[band] = image
    masks: dict[str, np.ndarray] = {}
    for region in manifest["regions"]:
        path = session_dir / region["mask_file"]
        mask = load_mask(path)
        if mask.shape != (
            int(manifest["image_size"]["height"]),
            int(manifest["image_size"]["width"]),
        ):
            raise ValueError(f"mask {region['id']} shape does not match image size")
        masks[region["id"]] = mask
    return {
        "session_dir": session_dir,
        "manifest": manifest,
        "manifest_sha256": sha256_file(manifest_path),
        "images": images,
        "image_sources": image_sources,
        "masks": masks,
    }


def compute_metric_maps_for_bundle(
    bundle: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, dict[str, np.ndarray]]:
    return {
        band: compute_frame_metric_maps(bundle["images"][band], config)
        for band in BAND_ORDER
    }
