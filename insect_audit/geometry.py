"""Geometry primitives shared by matching, clustering, and verification."""

from __future__ import annotations

from .models import Box


def box_iou(a: Box, b: Box) -> float:
    """Intersection over union for two boxes with positive area."""

    left = max(a.x1, b.x1)
    top = max(a.y1, b.y1)
    right = min(a.x2, b.x2)
    bottom = min(a.y2, b.y2)
    inter_w = max(0.0, right - left)
    inter_h = max(0.0, bottom - top)
    intersection = inter_w * inter_h
    union = a.area + b.area - intersection
    if union <= 0.0:
        return 0.0
    return max(0.0, min(1.0, intersection / union))


def normalized_box(box: Box, image_width: float, image_height: float) -> dict[str, float]:
    width = box.width / image_width
    height = box.height / image_height
    center_x = ((box.x1 + box.x2) / 2.0) / image_width
    center_y = ((box.y1 + box.y2) / 2.0) / image_height
    aspect = (box.width / image_width) / (box.height / image_height)
    return {
        "width": width,
        "height": height,
        "center_x": center_x,
        "center_y": center_y,
        "aspect": aspect,
        "log_aspect": __import__("math").log(max(aspect, 1e-9)),
    }
