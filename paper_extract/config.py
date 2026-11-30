"""Configuration defaults and validation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from .errors import E_INVALID_CONFIG, InputError


@dataclass
class Config:
    line_dark_threshold: int = 190
    line_gap_close: int = 2
    line_min_thickness: int = 1
    horizontal_min_length_ratio: float = 0.14
    vertical_min_length_px: int = 10
    table_cluster_y_gap: int = 100
    table_min_horizontal_lines: int = 3
    table_min_vertical_lines: int = 2
    table_min_area_ratio: float = 0.008
    table_max_area_ratio: float = 0.92
    figure_min_area_ratio: float = 0.004
    figure_max_area_ratio: float = 0.78
    region_min_aspect_ratio: float = 0.12
    region_max_aspect_ratio: float = 12.0
    region_duplicate_iou: float = 0.55
    caption_match_max_gap: int = 130
    caption_max_gap: int = 52
    figure_search_distance: int = 720
    figure_internal_blank_gap: int = 28
    boundary_merge_tolerance: float = 2.8
    ocr_row_tolerance_ratio: float = 0.38
    min_table_rows: int = 2
    min_table_cols: int = 2
    header_similarity_threshold: float = 0.72
    header_width_tolerance: float = 0.20
    continuation_require_label_match: bool = True
    continuation_max_page_gap: int = 1
    quality_bbox_rounding: int = 2
    quality_region_iou_threshold: float = 0.88
    primary_quality: str = "original"
    strict_exit: bool = False

    @classmethod
    def from_dict(cls, values: dict[str, Any] | None = None) -> "Config":
        if values is None:
            return cls()
        if not isinstance(values, dict):
            raise InputError(E_INVALID_CONFIG, "configuration root must be a JSON object")
        known = {field.name: field for field in fields(cls)}
        unknown = sorted(set(values) - set(known))
        if unknown:
            raise InputError(E_INVALID_CONFIG, f"unknown configuration keys: {', '.join(unknown)}")
        cleaned: dict[str, Any] = {}
        for key, value in values.items():
            if key in {"quality_bbox_rounding"}:
                cleaned[key] = int(value)
            elif isinstance(value, bool):
                cleaned[key] = value
            elif key in {"line_dark_threshold", "line_gap_close", "line_min_thickness", "vertical_min_length_px",
                         "table_cluster_y_gap", "table_min_horizontal_lines", "table_min_vertical_lines",
                         "caption_match_max_gap", "caption_max_gap", "figure_search_distance",
                         "figure_internal_blank_gap", "min_table_rows", "min_table_cols",
                         "continuation_max_page_gap"}:
                cleaned[key] = int(value)
            elif key == "primary_quality":
                cleaned[key] = str(value)
            elif key == "strict_exit":
                cleaned[key] = bool(value)
            else:
                cleaned[key] = float(value)
        config = cls(**cleaned)
        config.validate()
        return config

    @classmethod
    def load(cls, path: Path | None) -> "Config":
        if path is None:
            return cls()
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InputError(E_INVALID_CONFIG, f"cannot read config {path}: {exc}") from exc
        return cls.from_dict(values)

    def with_overrides(self, values: dict[str, Any]) -> "Config":
        merged = asdict(self)
        merged.update({key: value for key, value in values.items() if value is not None})
        return Config.from_dict(merged)

    def validate(self) -> None:
        if not 0 <= self.line_dark_threshold <= 255:
            raise InputError(E_INVALID_CONFIG, "line_dark_threshold must be in [0, 255]")
        if self.horizontal_min_length_ratio <= 0:
            raise InputError(E_INVALID_CONFIG, "horizontal_min_length_ratio must be positive")
        if self.table_min_area_ratio <= 0 or self.table_max_area_ratio <= self.table_min_area_ratio:
            raise InputError(E_INVALID_CONFIG, "invalid table area-ratio range")
        if self.region_min_aspect_ratio <= 0 or self.region_max_aspect_ratio <= self.region_min_aspect_ratio:
            raise InputError(E_INVALID_CONFIG, "invalid region aspect-ratio range")
        if not 0 <= self.header_similarity_threshold <= 1:
            raise InputError(E_INVALID_CONFIG, "header_similarity_threshold must be in [0, 1]")
        if not 0 <= self.header_width_tolerance <= 1:
            raise InputError(E_INVALID_CONFIG, "header_width_tolerance must be in [0, 1]")
        if self.quality_bbox_rounding < 0:
            raise InputError(E_INVALID_CONFIG, "quality_bbox_rounding must be non-negative")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

