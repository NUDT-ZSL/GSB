"""Dependency-free PNG diagnostic views and heatmaps."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np


_INFERNO_STOPS = np.asarray(
    [
        [0.001, 0.000, 0.014],
        [0.130, 0.047, 0.290],
        [0.330, 0.075, 0.420],
        [0.510, 0.123, 0.420],
        [0.690, 0.210, 0.380],
        [0.850, 0.330, 0.270],
        [0.960, 0.470, 0.160],
        [0.990, 0.650, 0.080],
        [0.990, 0.850, 0.190],
        [0.990, 0.990, 0.760],
    ],
    dtype=np.float64,
)


def _colorize(values: np.ndarray, vmin: float, vmax: float) -> np.ndarray:
    span = max(vmax - vmin, 1e-12)
    normalized = np.clip((values - vmin) / span, 0.0, 1.0)
    position = normalized * (len(_INFERNO_STOPS) - 1)
    low = np.floor(position).astype(np.int64)
    high = np.minimum(low + 1, len(_INFERNO_STOPS) - 1)
    fraction = (position - low)[..., None]
    color = _INFERNO_STOPS[low] * (1.0 - fraction) + _INFERNO_STOPS[high] * fraction
    return (color * 255.0 + 0.5).astype(np.uint8)


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, image: np.ndarray) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = np.asarray(image, dtype=np.uint8)
    height, width, channels = image.shape
    if channels != 3:
        raise ValueError("PNG image must be RGB")
    raw = b"".join(b"\x00" + image[y].tobytes() for y in range(height))
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)
    return path


def _upscale(image: np.ndarray, scale: int) -> np.ndarray:
    return np.repeat(np.repeat(image, scale, axis=0), scale, axis=1)


def _heatmap(values: np.ndarray, valid: np.ndarray, scale: int, vmin: float | None = None, vmax: float | None = None) -> np.ndarray:
    selected = values[valid] if np.any(valid) else values.reshape(-1)
    if vmin is None:
        vmin = float(np.min(selected))
    if vmax is None:
        vmax = float(np.max(selected))
    rgb = _colorize(np.nan_to_num(values, nan=vmin), vmin, vmax)
    rgb[~valid] = np.asarray([7, 8, 13], dtype=np.uint8)
    return _upscale(rgb, scale)


def _outline(image: np.ndarray, mask: np.ndarray, color: tuple[int, int, int], scale: int) -> None:
    height, width = mask.shape
    for y in range(height):
        for x in range(width):
            if not mask[y, x]:
                continue
            boundary = (
                x == 0
                or y == 0
                or x == width - 1
                or y == height - 1
                or not mask[y, x - 1]
                or not mask[y, x + 1]
                or not mask[y - 1, x]
                or not mask[y + 1, x]
            )
            if boundary:
                image[y * scale : (y + 1) * scale, x * scale : (x + 1) * scale] = color


def _cross(image: np.ndarray, x: int, y: int, color: tuple[int, int, int], scale: int, radius: int = 1) -> None:
    center_x = x * scale + scale // 2
    center_y = y * scale + scale // 2
    arm = max(scale, radius * scale)
    image[max(0, center_y - 1) : min(image.shape[0], center_y + 2), max(0, center_x - arm) : min(image.shape[1], center_x + arm + 1)] = color
    image[max(0, center_y - arm) : min(image.shape[0], center_y + arm + 1), max(0, center_x - 1) : min(image.shape[1], center_x + 2)] = color


def _rectangle(image: np.ndarray, bbox: list[int], color: tuple[int, int, int], scale: int) -> None:
    x0, y0, x1, y1 = bbox
    left = max(0, x0 * scale - 1)
    top = max(0, y0 * scale - 1)
    right = min(image.shape[1], (x1 + 1) * scale + 1)
    bottom = min(image.shape[0], (y1 + 1) * scale + 1)
    image[top : top + 2, left:right] = color
    image[bottom - 2 : bottom, left:right] = color
    image[top:bottom, left : left + 2] = color
    image[top:bottom, right - 2 : right] = color


def _peak_positions(values: np.ndarray, valid: np.ndarray, count: int, separation: int) -> list[tuple[int, int]]:
    flat = np.where(valid, values, -np.inf).reshape(-1)
    order = np.argsort(flat)[::-1]
    selected: list[tuple[int, int]] = []
    width = values.shape[1]
    for index in order:
        if not np.isfinite(flat[index]) or flat[index] <= 0.0:
            break
        y, x = divmod(int(index), width)
        if all((x - px) ** 2 + (y - py) ** 2 >= separation**2 for px, py in selected):
            selected.append((x, y))
        if len(selected) >= count:
            break
    return selected


def render_diagnostics(
    output_dir: str | Path,
    view_id: str,
    estimate: np.ndarray,
    reference: np.ndarray,
    initial_variance: np.ndarray,
    final_standard_error: np.ndarray,
    sample_count: np.ndarray,
    high_variance: np.ndarray,
    insufficient: np.ndarray,
    aberration_brightness: np.ndarray,
    regions: list[dict[str, Any]],
    valid: np.ndarray,
    signal_threshold: float,
    scale: int = 8,
) -> dict[str, str]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    reference_vmax = float(np.max(reference[valid])) if np.any(valid) else 1.0
    reference_vmax = max(reference_vmax, 1e-9)

    irradiance_path = output_dir / f"{view_id}_irradiance.png"
    reference_path = output_dir / f"{view_id}_reference_irradiance.png"
    count_path = output_dir / f"{view_id}_sample_count_heatmap.png"
    variance_path = output_dir / f"{view_id}_variance_heatmap.png"
    overlay_path = output_dir / f"{view_id}_diagnostic_overlay.png"

    write_png(irradiance_path, _heatmap(estimate, valid, scale, 0.0, reference_vmax))
    write_png(reference_path, _heatmap(reference, valid, scale, 0.0, reference_vmax))
    count_values = np.log1p(np.maximum(sample_count, 0).astype(np.float64))
    write_png(count_path, _heatmap(count_values, valid, scale))
    variance_values = np.sqrt(np.maximum(initial_variance, 0.0))
    write_png(variance_path, _heatmap(variance_values, valid, scale, 0.0, float(np.max(variance_values[valid])) if np.any(valid) else 1.0))

    overlay = _heatmap(estimate, valid, scale, 0.0, reference_vmax)
    _outline(overlay, insufficient & valid, (0, 220, 255), scale)
    _outline(overlay, high_variance & valid, (255, 0, 220), scale)
    signal_mask = (aberration_brightness >= signal_threshold) & valid
    _outline(overlay, signal_mask, (40, 255, 85), scale)
    for x, y in _peak_positions(initial_variance, valid & high_variance, count=24, separation=5):
        _cross(overlay, x, y, (255, 35, 220), scale)
    for region in regions:
        color = (255, 60, 60) if region["classification"] == "sampling_noise" else (50, 255, 90)
        _rectangle(overlay, region["bbox_xy"], color, scale)
        peak_x, peak_y = region["peak_xy"]
        _cross(overlay, peak_x, peak_y, (255, 255, 255), scale, radius=1)
    write_png(overlay_path, overlay)

    return {
        "irradiance": str(irradiance_path),
        "reference_irradiance": str(reference_path),
        "sample_count_heatmap": str(count_path),
        "variance_heatmap": str(variance_path),
        "diagnostic_overlay": str(overlay_path),
        "legend": {
            "cyan_outline": "sampling-insufficient pixels",
            "magenta_outline": "high-variance pixels",
            "magenta_cross": "top high-variance peak locations",
            "green_outline": "analytically attributed true aberration regions",
            "red_box": "sampling-noise regions",
            "white_cross": "region peak",
        },
    }
