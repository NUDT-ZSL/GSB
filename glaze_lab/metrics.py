from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class ColorStats:
    width: int
    height: int
    mean_rgb: tuple[float, float, float]
    dominant_rgb: tuple[float, float, float]
    dominant_hue_deg: float
    hue_hist: tuple[float, ...]
    mean_saturation: float
    mean_value: float

    def to_json(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "mean_rgb": list(self.mean_rgb),
            "dominant_rgb": list(self.dominant_rgb),
            "dominant_hue_deg": self.dominant_hue_deg,
            "hue_hist": list(self.hue_hist),
            "mean_saturation": self.mean_saturation,
            "mean_value": self.mean_value,
        }


def load_rgb(path: str | Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()


def rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    values = rgb.astype(np.float64) / 255.0
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    maximum = values.max(axis=2)
    minimum = values.min(axis=2)
    delta = maximum - minimum

    hue = np.zeros_like(maximum)
    non_zero = delta > 1e-12
    red_max = non_zero & (maximum == red)
    green_max = non_zero & (maximum == green) & ~red_max
    blue_max = non_zero & (maximum == blue) & ~red_max & ~green_max

    hue[red_max] = ((green[red_max] - blue[red_max]) / delta[red_max]) % 6.0
    hue[green_max] = (blue[green_max] - red[green_max]) / delta[green_max] + 2.0
    hue[blue_max] = (red[blue_max] - green[blue_max]) / delta[blue_max] + 4.0
    hue = hue * 60.0

    saturation = np.zeros_like(maximum)
    saturation[maximum > 1e-12] = delta[maximum > 1e-12] / maximum[maximum > 1e-12]
    return hue, saturation, maximum


def hue_histogram(
    rgb: np.ndarray, bins: int = 12
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    hue, saturation, value = rgb_to_hsv(rgb)
    weights = 0.05 + 0.95 * saturation * value
    indices = np.floor((hue % 360.0) * bins / 360.0).astype(np.int64)
    indices = np.clip(indices, 0, bins - 1)
    histogram = np.bincount(indices.ravel(), weights=weights.ravel(), minlength=bins)
    total = histogram.sum()
    if total <= 0:
        histogram = np.full(bins, 1.0 / bins, dtype=np.float64)
    else:
        histogram = histogram / total
    return histogram, hue, weights


def dominant_hue(histogram: np.ndarray) -> float:
    bins = len(histogram)
    centers = (np.arange(bins) + 0.5) * 360.0 / bins
    radians = np.deg2rad(centers)
    x = float(np.sum(histogram * np.cos(radians)))
    y = float(np.sum(histogram * np.sin(radians)))
    angle = float(np.rad2deg(np.arctan2(y, x))) % 360.0
    return angle


def color_stats(rgb: np.ndarray, bins: int = 12) -> ColorStats:
    histogram, hue, weights = hue_histogram(rgb, bins)
    dominant_bin = int(np.argmax(histogram))
    flat_hue = hue.ravel()
    flat_weights = weights.ravel()
    selected = (flat_hue >= dominant_bin * 360.0 / bins) & (
        flat_hue < (dominant_bin + 1) * 360.0 / bins
    )
    if selected.any() and flat_weights[selected].sum() > 0:
        flat_rgb = rgb.reshape(-1, 3)
        dominant_rgb = np.average(
            flat_rgb[selected], axis=0, weights=flat_weights[selected]
        )
    else:
        dominant_rgb = rgb.reshape(-1, 3).mean(axis=0)

    _, saturation, value = rgb_to_hsv(rgb)
    return ColorStats(
        width=int(rgb.shape[1]),
        height=int(rgb.shape[0]),
        mean_rgb=tuple(float(x) for x in rgb.reshape(-1, 3).mean(axis=0)),
        dominant_rgb=tuple(float(x) for x in dominant_rgb),
        dominant_hue_deg=dominant_hue(histogram),
        hue_hist=tuple(float(x) for x in histogram),
        mean_saturation=float(saturation.mean()),
        mean_value=float(value.mean()),
    )


def color_stats_from_file(path: str | Path, bins: int = 12) -> ColorStats:
    return color_stats(load_rgb(path), bins)


def circular_hue_distance(first_deg: float, second_deg: float) -> float:
    difference = abs(first_deg - second_deg) % 360.0
    difference = min(difference, 360.0 - difference)
    return difference / 180.0


def compare_rgb_histograms(
    generated_rgb: np.ndarray,
    reference_rgb: np.ndarray,
    *,
    bins: int = 12,
    histogram_weight: float = 0.72,
    dominant_hue_weight: float = 0.28,
) -> dict[str, Any]:
    generated_hist, _, _ = hue_histogram(generated_rgb, bins)
    reference_hist, _, _ = hue_histogram(reference_rgb, bins)
    total_variation = 0.5 * float(np.abs(generated_hist - reference_hist).sum())

    generated_hue = dominant_hue(generated_hist)
    reference_hue = dominant_hue(reference_hist)
    hue_distance = circular_hue_distance(generated_hue, reference_hue)
    fidelity_score = (
        histogram_weight * total_variation + dominant_hue_weight * hue_distance
    )

    deltas = generated_hist - reference_hist
    deviation_bin = int(np.argmax(np.abs(deltas)))
    width = 360.0 / bins
    deviation = {
        "bin": deviation_bin,
        "hue_range_deg": [deviation_bin * width, (deviation_bin + 1) * width],
        "generated_fraction": float(generated_hist[deviation_bin]),
        "reference_fraction": float(reference_hist[deviation_bin]),
        "delta": float(deltas[deviation_bin]),
    }
    if deltas[deviation_bin] > 0:
        deviation["description"] = (
            f"生成帧在 {deviation['hue_range_deg'][0]:.0f}-"
            f"{deviation['hue_range_deg'][1]:.0f}° 色相分区偏多"
        )
    else:
        deviation["description"] = (
            f"生成帧在 {deviation['hue_range_deg'][0]:.0f}-"
            f"{deviation['hue_range_deg'][1]:.0f}° 色相分区偏少"
        )

    return {
        "histogram_total_variation": total_variation,
        "dominant_hue_distance": hue_distance,
        "fidelity_score": fidelity_score,
        "generated_dominant_hue_deg": generated_hue,
        "reference_dominant_hue_deg": reference_hue,
        "generated_hue_hist": [float(x) for x in generated_hist],
        "reference_hue_hist": [float(x) for x in reference_hist],
        "major_deviation": deviation,
    }


def compare_image_files(
    generated_path: str | Path,
    reference_path: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    return compare_rgb_histograms(
        load_rgb(generated_path), load_rgb(reference_path), **kwargs
    )
