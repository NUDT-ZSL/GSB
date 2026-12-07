"""Background modelling, change-mask extraction and exclusion statistics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import SegmentationConfig
from .imageops import (
    binary_close,
    binary_open,
    bbox,
    dilate,
    remove_small_components,
    rgb_to_gray,
    rgb_to_hsv,
)


def read_rgb(path: str | Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def _area_distribution(mask: np.ndarray) -> dict[str, int]:
    height, width = mask.shape
    row_splits = np.array_split(np.arange(height), 3)
    column_splits = np.array_split(np.arange(width), 3)
    names = ("top", "middle", "bottom")
    column_names = ("left", "center", "right")
    result: dict[str, int] = {}
    for row_index, rows in enumerate(row_splits):
        for column_index, columns in enumerate(column_splits):
            section = mask[np.ix_(rows, columns)]
            result[f"{names[row_index]}_{column_names[column_index]}"] = int(section.sum())
    return result


@dataclass
class ChangeTracker:
    config: SegmentationConfig
    background: np.ndarray
    border_mask: np.ndarray
    glare_background: np.ndarray
    static_edges: np.ndarray
    previous_bbox: tuple[int, int, int, int] | None = None
    previous_area_ratio: float | None = None

    @classmethod
    def from_frames(
        cls,
        frames: list[np.ndarray],
        config: SegmentationConfig,
        background_frames: int = 5,
    ) -> "ChangeTracker":
        if not frames:
            raise ValueError("无法从空帧序列建立背景模型")
        height, width = frames[0].shape[:2]
        count = min(max(3, background_frames), len(frames)) if len(frames) >= 3 else len(frames)
        stack = np.stack([frame.astype(np.float32) for frame in frames[:count]], axis=0)
        background = np.median(stack, axis=0)
        border = np.zeros((height, width), dtype=bool)
        margin = max(0, config.border_margin_px)
        if margin:
            border[:margin, :] = True
            border[-margin:, :] = True
            border[:, :margin] = True
            border[:, -margin:] = True
        _, saturation, value = rgb_to_hsv(background.astype(np.uint8))
        glare = (value >= 0.985) & (saturation <= 0.10) & ~border
        gray = rgb_to_gray(background)
        gradient_x = np.abs(np.gradient(gray, axis=1))
        gradient_y = np.abs(np.gradient(gray, axis=0))
        strong_x = gradient_x > 36.0
        strong_y = gradient_y > 36.0
        vertical_columns = np.where(strong_x.mean(axis=0) > 0.35)[0]
        horizontal_rows = np.where(strong_y.mean(axis=1) > 0.35)[0]
        static_edges = np.zeros((height, width), dtype=bool)
        if vertical_columns.size:
            static_edges[:, vertical_columns] = True
        if horizontal_rows.size:
            static_edges[horizontal_rows, :] = True
        static_edges = dilate(static_edges, 3) & ~border & ~glare
        return cls(
            config=config,
            background=background,
            border_mask=border,
            glare_background=glare,
            static_edges=static_edges,
        )

    def _current_glare(self, image: np.ndarray) -> np.ndarray:
        _, saturation, value = rgb_to_hsv(image)
        return (
            (value * 255.0 >= self.config.glare_value_threshold)
            & (saturation <= self.config.glare_saturation_threshold)
        )

    def _exclusions(self, image: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
        border = self.border_mask
        current_glare = self._current_glare(image) & ~border
        glare = current_glare | (self.glare_background & ~border)
        static_edge = self.static_edges & ~border & ~glare
        excluded = border | glare | static_edge
        categories = {
            "fixed_border_and_edges": int(border.sum()),
            "specular_highlights": int((glare & ~border).sum()),
            "static_scene_edges": int(static_edge.sum()),
        }
        stats = {
            "excluded_pixels": int(excluded.sum()),
            "excluded_ratio": round(float(excluded.mean()), 6),
            "by_reason": categories,
            "spatial_distribution": _area_distribution(excluded),
            "mask_area_pixels": int(border.size - excluded.sum()),
        }
        return excluded, stats

    def segment(
        self, image: np.ndarray, dt_s: float
    ) -> tuple[np.ndarray, dict[str, Any]]:
        image_float = image.astype(np.float32)
        difference = np.max(np.abs(image_float - self.background), axis=2)
        excluded, exclusion_stats = self._exclusions(image)
        changed = (difference >= self.config.diff_threshold) & ~excluded
        if self.config.open_kernel > 1:
            changed = binary_open(changed, self.config.open_kernel)
        if self.config.close_kernel > 1:
            changed = binary_close(changed, self.config.close_kernel)
        changed = remove_small_components(changed, self.config.min_component_pixels)
        changed &= ~excluded

        height, width = changed.shape
        total_pixels = float(height * width)
        valid_pixels = float((~excluded).sum())
        area_pixels = int(changed.sum())
        area_ratio = area_pixels / total_pixels
        area_ratio_valid = area_pixels / max(valid_pixels, 1.0)
        current_bbox = bbox(changed)

        if current_bbox is None:
            bbox_width = bbox_height = bbox_diagonal = 0.0
            bbox_area = 0.0
        else:
            bbox_width = float(current_bbox[2])
            bbox_height = float(current_bbox[3])
            bbox_diagonal = math.hypot(bbox_width, bbox_height)
            bbox_area = bbox_width * bbox_height

        if self.previous_bbox is None:
            previous_diagonal = 0.0
        else:
            previous_diagonal = math.hypot(
                float(self.previous_bbox[2]), float(self.previous_bbox[3])
            )
        if previous_diagonal > 1e-9 and dt_s > 1e-9:
            bbox_expansion_rate = (bbox_diagonal - previous_diagonal) / (
                previous_diagonal * dt_s
            )
            bbox_growth_px_s = (bbox_diagonal - previous_diagonal) / dt_s
        else:
            bbox_expansion_rate = 0.0
            bbox_growth_px_s = 0.0
        if self.previous_area_ratio is None or dt_s <= 1e-9:
            area_growth_rate = 0.0
        else:
            area_growth_rate = (area_ratio - self.previous_area_ratio) / dt_s

        stats = {
            "mask_pixels": area_pixels,
            "area_ratio": round(float(area_ratio), 6),
            "area_ratio_valid_region": round(float(area_ratio_valid), 6),
            "bbox": list(current_bbox) if current_bbox else None,
            "bbox_width_px": round(bbox_width, 3),
            "bbox_height_px": round(bbox_height, 3),
            "bbox_area_px": round(bbox_area, 3),
            "bbox_diagonal_px": round(bbox_diagonal, 3),
            "bbox_expansion_rate": round(float(bbox_expansion_rate), 6),
            "bbox_growth_px_s": round(float(bbox_growth_px_s), 3),
            "area_growth_rate": round(float(area_growth_rate), 6),
            "exclusions": exclusion_stats,
        }
        self.previous_bbox = current_bbox
        self.previous_area_ratio = area_ratio
        return changed, stats
