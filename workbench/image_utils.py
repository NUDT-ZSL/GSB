"""Deterministic image, color and histogram helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def ensure_rgb(image: Image.Image) -> Image.Image:
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


def load_rgb(path: str | Path) -> Image.Image:
    with Image.open(path) as image:
        return ensure_rgb(image).copy()


def normalized_region(
    bbox: tuple[float, float, float, float],
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    x, y, box_width, box_height = bbox
    left = max(0, min(width - 1, int(round(x * width))))
    top = max(0, min(height - 1, int(round(y * height))))
    right = max(left + 1, min(width, int(round((x + box_width) * width))))
    bottom = max(top + 1, min(height, int(round((y + box_height) * height))))
    return left, top, right, bottom


def crop_normalized(
    image: Image.Image | np.ndarray,
    bbox: tuple[float, float, float, float] | None = None,
) -> np.ndarray:
    array = np.asarray(image, dtype=np.uint8)
    if bbox is None:
        return array
    left, top, right, bottom = normalized_region(
        bbox, array.shape[1], array.shape[0]
    )
    return array[top:bottom, left:right]


def rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    values = rgb.astype(np.float64) / 255.0
    red, green, blue = values[..., 0], values[..., 1], values[..., 2]
    maximum = np.max(values, axis=-1)
    minimum = np.min(values, axis=-1)
    delta = maximum - minimum
    hue = np.zeros_like(maximum)
    mask = delta > 1e-12
    red_mask = mask & (maximum == red)
    green_mask = mask & (maximum == green)
    blue_mask = mask & (maximum == blue)
    hue[red_mask] = ((green[red_mask] - blue[red_mask]) / delta[red_mask]) % 6.0
    hue[green_mask] = ((blue[green_mask] - red[green_mask]) / delta[green_mask]) + 2.0
    hue[blue_mask] = ((red[blue_mask] - green[blue_mask]) / delta[blue_mask]) + 4.0
    hue = hue * 60.0
    saturation = np.zeros_like(maximum)
    nonzero = maximum > 1e-12
    saturation[nonzero] = delta[nonzero] / maximum[nonzero]
    return np.stack([hue, saturation, maximum], axis=-1)


def hsv_to_rgb(hsv: np.ndarray) -> np.ndarray:
    hue = np.mod(hsv[..., 0], 360.0) / 60.0
    saturation = np.clip(hsv[..., 1], 0.0, 1.0)
    value = np.clip(hsv[..., 2], 0.0, 1.0)
    sector = np.floor(hue).astype(np.int64) % 6
    fraction = hue - np.floor(hue)
    p = value * (1.0 - saturation)
    q = value * (1.0 - saturation * fraction)
    t = value * (1.0 - saturation * (1.0 - fraction))
    red = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [value, q, p, p, t, value],
    )
    green = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [t, value, value, q, p, p],
    )
    blue = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5],
        [p, p, t, value, value, q],
    )
    return np.stack([red, green, blue], axis=-1)


def luminance(rgb: np.ndarray) -> np.ndarray:
    array = np.asarray(rgb)
    values = array.astype(np.float64)
    if np.issubdtype(array.dtype, np.integer) or float(values.max()) > 1.5:
        values = values / 255.0
    else:
        values = np.clip(values, 0.0, 1.0)
    return 0.2126 * values[..., 0] + 0.7152 * values[..., 1] + 0.0722 * values[..., 2]


def dominant_tone(image: Image.Image | np.ndarray) -> dict[str, Any]:
    array = np.asarray(image, dtype=np.uint8)
    hsv = rgb_to_hsv(array)
    saturation_weights = np.clip(hsv[..., 1] * 2.0, 0.0, 1.0)
    if float(saturation_weights.sum()) <= 1e-9:
        mean_rgb = array.reshape(-1, 3).mean(axis=0)
        return {
            "hue_deg": None,
            "saturation": 0.0,
            "value": float(luminance(array).mean()),
            "rgb": [int(round(channel)) for channel in mean_rgb],
        }
    radians = np.deg2rad(hsv[..., 0])
    sine = float((np.sin(radians) * saturation_weights).sum())
    cosine = float((np.cos(radians) * saturation_weights).sum())
    hue = float(np.rad2deg(np.arctan2(sine, cosine)) % 360.0)
    hue_bins = np.floor(hsv[..., 0] / 5.0).astype(np.int64) % 72
    histogram = np.bincount(
        hue_bins.ravel(),
        weights=saturation_weights.ravel(),
        minlength=72,
    )
    dominant_bin = int(np.argmax(histogram))
    center_hue = dominant_bin * 5.0 + 2.5
    difference = np.abs((hsv[..., 0] - center_hue + 180.0) % 360.0 - 180.0)
    selected = array[(difference <= 7.5) & (hsv[..., 1] >= 0.18)]
    if selected.size == 0:
        selected = array.reshape(-1, 3)
    rgb = selected.reshape(-1, 3).mean(axis=0)
    return {
        "hue_deg": round(hue, 4),
        "saturation": round(
            float(np.mean(hsv[..., 1], where=saturation_weights > 0)), 4
        ),
        "value": round(float(np.mean(hsv[..., 2])), 4),
        "rgb": [int(round(channel)) for channel in rgb],
    }


def circular_hue_distance(first: float, second: float) -> float:
    difference = abs((float(first) - float(second)) % 360.0)
    return min(difference, 360.0 - difference)


def color_histogram(
    image: Image.Image | np.ndarray,
    bbox: tuple[float, float, float, float] | None = None,
    bins: int = 8,
) -> np.ndarray:
    region = crop_normalized(image, bbox)
    if region.size == 0:
        return np.zeros(bins * bins * bins, dtype=np.float64)
    quantized = (region.astype(np.int64) * bins) // 256
    quantized = np.clip(quantized, 0, bins - 1)
    indices = (
        quantized[..., 0] * bins * bins
        + quantized[..., 1] * bins
        + quantized[..., 2]
    )
    histogram = np.bincount(
        indices.ravel(), minlength=bins * bins * bins
    ).astype(np.float64)
    total = float(histogram.sum())
    if total > 0:
        histogram /= total
    return histogram


def histogram_distance(first: np.ndarray, second: np.ndarray) -> float:
    return round(float(0.5 * np.abs(first - second).sum()), 8)


def grain_estimate(image: Image.Image | np.ndarray) -> float:
    array = np.asarray(image, dtype=np.float64) / 255.0
    padded = np.pad(array, ((1, 1), (1, 1), (0, 0)), mode="edge")
    neighbors = (
        padded[:-2, 1:-1]
        + padded[2:, 1:-1]
        + padded[1:-1, :-2]
        + padded[1:-1, 2:]
    ) / 4.0
    residual = array - neighbors
    return round(float(np.sqrt(np.mean(residual * residual))), 6)


def image_pixel_sha256(image: Image.Image | np.ndarray) -> str:
    import hashlib

    array = np.asarray(image, dtype=np.uint8)
    return hashlib.sha256(array.tobytes()).hexdigest()
