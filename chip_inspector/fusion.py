"""Circuit-layout alpha compositing and registration reporting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


def _hex_to_rgb(value: str) -> np.ndarray:
    text = value.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"Invalid layer color: {value}")
    return np.asarray(
        [int(text[index : index + 2], 16) for index in (0, 2, 4)],
        dtype=np.float64,
    ) / 255.0


def _polygon_mask(
    polygons: list[list[list[float]]],
    width: int,
    height: int,
    supersample: int = 3,
) -> np.ndarray:
    canvas = Image.new("L", (width * supersample, height * supersample), 0)
    draw = ImageDraw.Draw(canvas)
    for polygon in polygons:
        points = [
            (float(point[0]) * supersample, float(point[1]) * supersample)
            for point in polygon
        ]
        if len(points) >= 3:
            draw.polygon(points, fill=255)
    canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    return np.asarray(canvas, dtype=np.float64) / 255.0


def display_contrast(image: np.ndarray, low_percentile: float = 1.0, high_percentile: float = 99.5) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    low = float(np.percentile(array, low_percentile))
    high = float(np.percentile(array, high_percentile))
    if high <= low + 1e-9:
        return np.clip(array, 0.0, 1.0)
    return np.clip((array - low) / (high - low), 0.0, 1.0)


def fuse_layout(
    image: np.ndarray,
    layout: dict[str, Any],
    registration_residual: dict[str, Any],
    display_stretch: bool = True,
    display_crop_px: int = 0,
) -> tuple[np.ndarray, dict[str, Any]]:
    base_gray = (
        display_contrast(image) if display_stretch else np.clip(image, 0.0, 1.0)
    )
    base = np.repeat(base_gray[..., None], 3, axis=2)
    height, width = base_gray.shape
    layers = sorted(layout["layers"], key=lambda layer: float(layer["z_order"]))
    operation_log: list[dict[str, Any]] = []
    for layer in layers:
        opacity = float(layer["opacity"])
        if not (0.0 <= opacity <= 1.0):
            raise ValueError(f"Layer opacity out of range: {layer['name']}")
        mask = _polygon_mask(layer["polygons"], width, height)
        alpha = (mask * opacity)[..., None]
        color = _hex_to_rgb(layer["color"])
        base = base * (1.0 - alpha) + color[None, None, :] * alpha
        operation_log.append(
            {
                "name": layer["name"],
                "layer_no": int(layer["layer_no"]),
                "z_order": float(layer["z_order"]),
                "color": layer["color"],
                "opacity": opacity,
                "polygon_count": len(layer["polygons"]),
                "operation": "source_over",
            }
        )
    metrics = {
        "layer_count": len(layers),
        "layer_order": [layer["name"] for layer in layers],
        "operations": operation_log,
        "registration_residual": registration_residual,
        "marker_registration_rms_px": registration_residual.get(
            "marker_residual_rms_px"
        ),
        "marker_registration_max_px": registration_residual.get(
            "marker_residual_max_px"
        ),
        "pass": bool(registration_residual.get("pass", False)),
    }
    result = np.clip(base, 0.0, 1.0)
    crop = max(0, int(display_crop_px))
    if crop:
        result = result[crop:-crop, crop:-crop]
        metrics["display_crop_px"] = crop
    return result, metrics

