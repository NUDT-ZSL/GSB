"""Occlusion-safe subtitle and picture-in-picture layout."""

from __future__ import annotations

from typing import Any

import numpy as np

from .constants import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    FRAME_HEIGHT,
    FRAME_WIDTH,
    MIN_PIP_INSET_PX,
    SUBTITLE_HEIGHT_PX,
    SUBTITLE_WIDTH_PX,
)


def _rect(x: int, y: int, width: int, height: int) -> dict[str, int]:
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def _source_rectangle(rect: dict[str, int]) -> tuple[int, int, int, int]:
    scale_x = FRAME_WIDTH / CANVAS_WIDTH
    scale_y = FRAME_HEIGHT / CANVAS_HEIGHT
    x0 = max(0, int(np.floor(rect["x"] * scale_x)))
    y0 = max(0, int(np.floor(rect["y"] * scale_y)))
    x1 = min(FRAME_WIDTH, int(np.ceil((rect["x"] + rect["width"]) * scale_x)))
    y1 = min(FRAME_HEIGHT, int(np.ceil((rect["y"] + rect["height"]) * scale_y)))
    return x0, y0, x1, y1


def subtitle_mask_metrics(
    masks: np.ndarray, subtitle_rect: dict[str, int]
) -> dict[str, Any]:
    """Compute exact mask overlap for every frame, using source-mask pixels."""

    if masks.ndim != 3:
        raise ValueError("masks must be NxHxW")
    x0, y0, x1, y1 = _source_rectangle(subtitle_rect)
    area = max(1, (x1 - x0) * (y1 - y0))
    overlaps = []
    ratios = []
    for frame_mask in masks:
        overlap = int(np.count_nonzero(frame_mask[y0:y1, x0:x1]))
        overlaps.append(overlap)
        ratios.append(overlap / area)
    return {
        "overlap_pixels_max": int(max(overlaps)) if overlaps else 0,
        "overlap_pixels_total": int(sum(overlaps)),
        "coverage_ratio_max": float(max(ratios)) if ratios else 0.0,
        "coverage_ratio_mean": float(np.mean(ratios)) if ratios else 0.0,
        "frame_overlaps": overlaps,
        "source_rectangle": {"x0": x0, "y0": y0, "x1": x1, "y1": y1},
    }


def _union_mask(masks: np.ndarray) -> np.ndarray:
    if masks.size == 0:
        return np.zeros((FRAME_HEIGHT, FRAME_WIDTH), dtype=np.uint8)
    return np.any(masks, axis=0).astype(np.uint8)


def _safe_subtitle_rect(
    union_mask: np.ndarray, pip_rect: dict[str, int]
) -> dict[str, int] | None:
    """Find a clear rectangle, preferring the legible top band."""

    widths = [SUBTITLE_WIDTH_PX, 560, 520, 480, 420, 360, 300, 240]
    heights = [SUBTITLE_HEIGHT_PX, 30, 26, 22]
    for height in heights:
        for width in widths:
            x = (CANVAS_WIDTH - width) // 2
            for y in range(4, CANVAS_HEIGHT - height - 4, 2):
                rect = _rect(x, y, width, height)
                if _rectangles_overlap(rect, pip_rect, gap=6):
                    continue
                x0, y0, x1, y1 = _source_rectangle(rect)
                if np.count_nonzero(union_mask[y0:y1, x0:x1]) == 0:
                    return rect
    return None


def _rectangles_overlap(
    first: dict[str, int], second: dict[str, int], *, gap: int = 0
) -> bool:
    return not (
        first["x"] + first["width"] + gap <= second["x"]
        or second["x"] + second["width"] + gap <= first["x"]
        or first["y"] + first["height"] + gap <= second["y"]
        or second["y"] + second["height"] + gap <= first["y"]
    )


def _rectangle_gap(first: dict[str, int], second: dict[str, int]) -> int:
    horizontal_gap = max(
        first["x"] - (second["x"] + second["width"]),
        second["x"] - (first["x"] + first["width"]),
        0,
    )
    vertical_gap = max(
        first["y"] - (second["y"] + second["height"]),
        second["y"] - (first["y"] + first["height"]),
        0,
    )
    return int(max(horizontal_gap, vertical_gap))


def create_layout(
    masks: np.ndarray,
    *,
    main_camera: str,
    pip_camera: str,
    subtitle_text: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a deterministic occlusion-safe segment layout."""

    overrides = overrides or {}
    pip_width = 224
    pip_height = 126
    pip_rect = _rect(
        CANVAS_WIDTH - pip_width - MIN_PIP_INSET_PX - 2,
        CANVAS_HEIGHT - pip_height - MIN_PIP_INSET_PX - 2,
        pip_width,
        pip_height,
    )
    if "pip" in overrides:
        incoming = overrides["pip"]
        pip_rect = _rect(
            int(incoming.get("x", pip_rect["x"])),
            int(incoming.get("y", pip_rect["y"])),
            int(incoming.get("width", pip_rect["width"])),
            int(incoming.get("height", pip_rect["height"])),
        )

    union = _union_mask(masks)
    if "subtitle" in overrides:
        subtitle_rect = _rect(
            int(overrides["subtitle"].get("x", 20)),
            int(overrides["subtitle"].get("y", 6)),
            int(overrides["subtitle"].get("width", SUBTITLE_WIDTH_PX)),
            int(overrides["subtitle"].get("height", SUBTITLE_HEIGHT_PX)),
        )
    else:
        subtitle_rect = _safe_subtitle_rect(union, pip_rect)
        if subtitle_rect is None:
            subtitle_rect = _rect(20, 6, SUBTITLE_WIDTH_PX, SUBTITLE_HEIGHT_PX)

    metrics = subtitle_mask_metrics(masks, subtitle_rect)
    inset = {
        "left": pip_rect["x"],
        "top": pip_rect["y"],
        "right": CANVAS_WIDTH - pip_rect["x"] - pip_rect["width"],
        "bottom": CANVAS_HEIGHT - pip_rect["y"] - pip_rect["height"],
    }
    inset_min = min(inset.values())
    subtitle_pip_gap = _rectangle_gap(subtitle_rect, pip_rect)
    constraints = {
        "subtitle_zero_mask_overlap": metrics["overlap_pixels_max"] == 0,
        "pip_inside_canvas": (
            pip_rect["x"] >= 0
            and pip_rect["y"] >= 0
            and pip_rect["x"] + pip_rect["width"] <= CANVAS_WIDTH
            and pip_rect["y"] + pip_rect["height"] <= CANVAS_HEIGHT
        ),
        "pip_main_min_inset_px": MIN_PIP_INSET_PX,
        "pip_main_inset_px": inset,
        "pip_main_gap_ok": inset_min >= MIN_PIP_INSET_PX,
        "subtitle_pip_gap_px": subtitle_pip_gap,
        "subtitle_pip_gap_ok": subtitle_pip_gap >= 6,
    }
    return {
        "canvas": {"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT},
        "main": {
            "camera": main_camera,
            **_rect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT),
        },
        "pip": {
            "camera": pip_camera,
            **pip_rect,
            "border_px": 3,
        },
        "subtitle": {
            **subtitle_rect,
            "text": subtitle_text,
            "font_scale": 3,
        },
        "mask_metrics": metrics,
        "constraints": constraints,
    }


def layout_quality(layout: dict[str, Any]) -> dict[str, Any]:
    metrics = layout["mask_metrics"]
    constraints = layout["constraints"]
    reasons = []
    if metrics["coverage_ratio_max"] > 0 or metrics["overlap_pixels_max"] > 0:
        reasons.append("subtitle_occlusion_nonzero")
    if not constraints["pip_main_gap_ok"]:
        reasons.append("pip_main_gap_below_minimum")
    if not constraints["pip_inside_canvas"]:
        reasons.append("pip_outside_canvas")
    if not constraints["subtitle_pip_gap_ok"]:
        reasons.append("subtitle_pip_overlap_or_too_close")
    return {
        "passes": len(reasons) == 0,
        "reasons": reasons,
        "subtitle_coverage_ratio_max": metrics["coverage_ratio_max"],
        "subtitle_overlap_pixels_max": metrics["overlap_pixels_max"],
    }
