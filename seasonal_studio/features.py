from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

import imageio.v2 as imageio
import numpy as np

from .utils import round_number

FRAME_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}


def list_frame_files(frames_dir: Path) -> list[Path]:
    if not frames_dir.is_dir():
        return []
    return sorted(
        path
        for path in frames_dir.iterdir()
        if path.is_file() and path.suffix.lower() in FRAME_EXTENSIONS
    )


def load_rgb_frame(path: Path) -> np.ndarray:
    image = np.asarray(imageio.imread(path))
    if image.ndim == 2:
        image = np.repeat(image[:, :, None], 3, axis=2)
    if image.shape[2] == 4:
        image = image[:, :, :3]
    if image.shape[2] != 3:
        raise ValueError(f"unsupported frame shape {image.shape}")
    if image.dtype != np.uint8:
        if np.issubdtype(image.dtype, np.floating):
            image = np.clip(image * (255.0 if image.max(initial=0) <= 1.0 else 1.0), 0, 255)
        image = image.astype(np.uint8)
    return np.ascontiguousarray(image)


def _skew(values: np.ndarray) -> float:
    centered = values - values.mean()
    variance = float(np.mean(centered * centered))
    if variance <= 1e-12:
        return 0.0
    return float(np.mean(centered**3) / (variance**1.5))


def _entropy(luminance: np.ndarray) -> float:
    histogram, _ = np.histogram(luminance, bins=32, range=(0.0, 1.0))
    probabilities = histogram.astype(np.float64) / max(float(histogram.sum()), 1.0)
    probabilities = probabilities[probabilities > 0.0]
    return float(-np.sum(probabilities * np.log2(probabilities)) / 5.0)


def _frame_features(image: np.ndarray) -> dict[str, float]:
    rgb = image.astype(np.float64) / 255.0
    red = rgb[:, :, 0]
    green = rgb[:, :, 1]
    blue = rgb[:, :, 2]
    luminance = 0.299 * red + 0.587 * green + 0.114 * blue

    maximum = rgb.max(axis=2)
    minimum = rgb.min(axis=2)
    delta = maximum - minimum
    saturation = np.divide(delta, maximum, out=np.zeros_like(delta), where=maximum > 1e-9)

    hue = np.zeros_like(maximum)
    nonzero = delta > 1e-9
    red_match = nonzero & (maximum == red)
    green_match = nonzero & (maximum == green)
    blue_match = nonzero & (maximum == blue)
    hue[red_match] = ((green[red_match] - blue[red_match]) / delta[red_match]) % 6.0
    hue[green_match] = (blue[green_match] - red[green_match]) / delta[green_match] + 2.0
    hue[blue_match] = (red[blue_match] - green[blue_match]) / delta[blue_match] + 4.0
    hue = hue / 6.0

    gradient_x = np.abs(np.diff(luminance, axis=1))
    gradient_y = np.abs(np.diff(luminance, axis=0))
    gradient = float((gradient_x.mean() + gradient_y.mean()) * 0.5)
    gradient_energy = float(
        (np.mean(gradient_x * gradient_x) + np.mean(gradient_y * gradient_y)) * 0.5
    )
    edge_density = float(
        (
            np.mean(gradient_x > 0.08) + np.mean(gradient_y > 0.08)
        )
        * 0.5
    )

    green_ratio = float(np.mean((green > red * 1.08) & (green > blue * 1.08)))
    warm_ratio = float(np.mean((red > 0.42) & (red > green * 1.08) & (green >= blue * 0.92)))
    yellow_ratio = float(np.mean((red > 0.48) & (green > 0.42) & (blue < 0.38)))
    brown_ratio = float(
        np.mean((red > green * 1.04) & (green > blue * 1.10) & (red < 0.72))
    )
    white_ratio = float(np.mean((maximum > 0.72) & (saturation < 0.20)))
    cool_ratio = float(np.mean((blue >= red * 0.98) & (blue > green * 0.96) & (red < 0.68)))

    return {
        "rgb_mean_r": float(red.mean()),
        "rgb_mean_g": float(green.mean()),
        "rgb_mean_b": float(blue.mean()),
        "rgb_std_r": float(red.std()),
        "rgb_std_g": float(green.std()),
        "rgb_std_b": float(blue.std()),
        "rgb_skew_r": _skew(red),
        "rgb_skew_g": _skew(green),
        "rgb_skew_b": _skew(blue),
        "hue_mean": float(
            math.atan2(float(np.sin(hue * 2.0 * math.pi).mean()), float(np.cos(hue * 2.0 * math.pi).mean()))
            / (2.0 * math.pi)
            % 1.0
        ),
        "saturation_mean": float(saturation.mean()),
        "brightness_mean": float(luminance.mean()),
        "brightness_std": float(luminance.std()),
        "gradient_mean": gradient,
        "gradient_energy": gradient_energy,
        "edge_density": edge_density,
        "luminance_entropy": _entropy(luminance),
        "green_ratio": green_ratio,
        "warm_ratio": warm_ratio,
        "yellow_ratio": yellow_ratio,
        "brown_ratio": brown_ratio,
        "white_ratio": white_ratio,
        "cool_ratio": cool_ratio,
        "contrast": float(np.percentile(luminance, 90) - np.percentile(luminance, 10)),
    }


def extract_feature_summary(frames: Iterable[Path], max_frames: int = 32) -> dict[str, float]:
    paths = list(frames)
    if not paths:
        raise ValueError("frame sequence is empty")
    if len(paths) > max_frames:
        indices = np.linspace(0, len(paths) - 1, max_frames)
        paths = [paths[int(round(index))] for index in indices]

    frame_values = [_frame_features(load_rgb_frame(path)) for path in paths]
    keys = sorted(frame_values[0])
    summary: dict[str, float] = {}
    for key in keys:
        values = np.asarray([row[key] for row in frame_values], dtype=np.float64)
        summary[f"{key}_mean"] = round_number(float(values.mean()))
        summary[f"{key}_temporal_std"] = round_number(float(values.std()))
    summary["frames_sampled"] = float(len(paths))
    return summary
