from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import mask_boundary


def gray_to_rgb(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim == 2:
        if not np.issubdtype(arr.dtype, np.integer):
            arr = np.clip(np.rint(arr), 0, 255).astype(np.uint8)
        return np.stack([arr, arr, arr], axis=-1)
    return np.clip(arr, 0, 255).astype(np.uint8)


def tint_mask(rgb: np.ndarray, mask: np.ndarray, color: tuple[int, int, int], alpha: float) -> None:
    binary = np.asarray(mask, dtype=bool)
    region = rgb[binary].astype(np.float64)
    tinted = np.asarray(color, dtype=np.float64)[None, :]
    rgb[binary] = np.clip(region * (1.0 - alpha) + tinted * alpha, 0, 255).astype(np.uint8)


def draw_disk(rgb: np.ndarray, x: float, y: float, radius: int, color: tuple[int, int, int]) -> None:
    height, width = rgb.shape[:2]
    x0 = max(0, int(np.floor(x - radius - 1)))
    x1 = min(width, int(np.ceil(x + radius + 2)))
    y0 = max(0, int(np.floor(y - radius - 1)))
    y1 = min(height, int(np.ceil(y + radius + 2)))
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    disk = (xx - x) ** 2 + (yy - y) ** 2 <= radius * radius + 0.25
    rgb[y0:y1, x0:x1][disk] = color


def draw_line(
    rgb: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: tuple[int, int, int],
    thickness: int = 1,
) -> None:
    steps = max(2, int(max(abs(x1 - x0), abs(y1 - y0)) * 2))
    xs = np.linspace(x0, x1, steps)
    ys = np.linspace(y0, y1, steps)
    radius = max(0, thickness - 1)
    for x, y in zip(xs, ys):
        draw_disk(rgb, float(x), float(y), radius, color)


def make_mask_overlay(
    scan: np.ndarray,
    stroke_masks: np.ndarray,
    stroke_colors: list[tuple[int, int, int]],
    bleed_contour: np.ndarray | None = None,
) -> np.ndarray:
    rgb = gray_to_rgb(scan)
    for index, mask in enumerate(stroke_masks):
        color = stroke_colors[index % len(stroke_colors)]
        tint_mask(rgb, mask, color, alpha=0.24)
        boundary = mask_boundary(mask)
        rgb[boundary] = color
    if bleed_contour is not None and np.any(bleed_contour):
        contour = np.asarray(bleed_contour, dtype=bool)
        rgb[contour] = (0, 255, 255)
    return rgb


def make_order_overlay(
    suppressed: np.ndarray,
    stroke_masks: np.ndarray,
    order_result: dict[str, Any],
) -> np.ndarray:
    rgb = gray_to_rgb(suppressed)
    references = {item["stroke_id"]: item for item in order_result.get("stroke_references", [])}
    for index, mask in enumerate(stroke_masks):
        stroke_id = index + 1
        hex_color = references.get(stroke_id, {}).get("color_hex", "#1d7fe0")
        color = tuple(int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
        tint_mask(rgb, mask, color, alpha=0.20)
        rgb[mask_boundary(mask)] = color
    for stroke_id in order_result.get("reversed_stroke_ids", []):
        index = int(stroke_id) - 1
        if 0 <= index < len(stroke_masks):
            boundary = mask_boundary(stroke_masks[index])
            rgb[boundary] = (255, 0, 0)
            padded = np.pad(boundary, 1, mode="constant")
            thick = (
                boundary
                | padded[:-2, 1:-1]
                | padded[2:, 1:-1]
                | padded[1:-1, :-2]
                | padded[1:-1, 2:]
            )
            rgb[thick] = (255, 0, 0)
    return rgb


def make_stroke_review_image(
    suppressed: np.ndarray,
    stroke_masks: np.ndarray,
    stroke_row: int,
    offset_info: dict[str, Any],
    stroke_colors: list[tuple[int, int, int]],
    *,
    pad_px: int = 34,
    scale: int = 2,
    sample_stride: int = 5,
) -> np.ndarray:
    target_mask = stroke_masks[stroke_row].astype(bool)
    coords = np.argwhere(target_mask)
    y_min, x_min = coords.min(axis=0)
    y_max, x_max = coords.max(axis=0)
    height, width = target_mask.shape
    y0 = max(0, int(y_min) - pad_px)
    y1 = min(height, int(y_max) + pad_px + 1)
    x0 = max(0, int(x_min) - pad_px)
    x1 = min(width, int(x_max) + pad_px + 1)

    rgb = gray_to_rgb(suppressed[y0:y1, x0:x1])
    for index, mask in enumerate(stroke_masks):
        crop_mask = mask[y0:y1, x0:x1].astype(bool)
        color = stroke_colors[index % len(stroke_colors)]
        if index == stroke_row:
            tint_mask(rgb, crop_mask, (0, 224, 255), alpha=0.30)
            rgb[mask_boundary(crop_mask)] = (255, 230, 0)
        else:
            tint_mask(rgb, crop_mask, color, alpha=0.10)

    samples = offset_info.get("samples", [])
    for sample_index, sample in enumerate(samples):
        if sample_index % sample_stride != 0:
            continue
        gx = float(sample["col"]) - x0
        gy = float(sample["row"]) - y0
        nx = float(sample["normal_x"])
        ny = float(sample["normal_y"])
        offset = float(sample["offset_estimate_px"])
        end_x = gx + nx * offset
        end_y = gy + ny * offset
        draw_line(rgb, gx, gy, end_x, end_y, (255, 45, 45), thickness=1)
        draw_disk(rgb, gx, gy, 1, (255, 255, 255))
        draw_disk(rgb, end_x, end_y, 1, (255, 45, 45))

    if scale > 1:
        rgb = np.repeat(np.repeat(rgb, scale, axis=0), scale, axis=1)
    return rgb
