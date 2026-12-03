"""Configuration, template layout and deterministic fingerprints."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Box:
    """Axis-aligned pixel rectangle ``(x0, y0, x1, y1)``."""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError(f"invalid box: {self}")

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    def as_list(self) -> list[int]:
        return [int(self.x0), int(self.y0), int(self.x1), int(self.y1)]

    @classmethod
    def from_list(cls, value: Any) -> "Box":
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ValueError(f"box must be a 4-element list, got {value!r}")
        return cls(*(int(round(float(v))) for v in value))

    def intersection(self, other: "Box") -> "Box | None":
        x0, y0 = max(self.x0, other.x0), max(self.y0, other.y0)
        x1, y1 = min(self.x1, other.x1), min(self.y1, other.y1)
        if x1 <= x0 or y1 <= y0:
            return None
        return Box(x0, y0, x1, y1)

    def iou(self, other: "Box") -> float:
        inter = self.intersection(other)
        if inter is None:
            return 0.0
        union = self.area + other.area - inter.area
        return inter.area / union if union > 0 else 0.0

    def containment(self, other: "Box") -> float:
        """Fraction of ``other`` covered by this box."""
        inter = self.intersection(other)
        if inter is None or other.area == 0:
            return 0.0
        return inter.area / other.area

    def shifted(self, dx: int = 0, dy: int = 0) -> "Box":
        return Box(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy)


@dataclass
class TemplateLayout:
    """Reference layout of a contract template version."""

    version: str = "template-v1"
    page_width: int = 900
    page_height: int = 1200
    margin_x: int = 80
    margin_y: int = 90
    seal_reference: Box = field(default_factory=lambda: Box(175, 890, 335, 1050))
    signature_reference: Box = field(
        default_factory=lambda: Box(500, 905, 830, 1055)
    )
    position_tolerance_px: float = 60.0
    text_overlap_ratio_thresh: float = 0.15

    def safe_rect(self) -> Box:
        return Box(
            self.margin_x,
            self.margin_y,
            self.page_width - self.margin_x,
            self.page_height - self.margin_y,
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["seal_reference"] = self.seal_reference.as_list()
        data["signature_reference"] = self.signature_reference.as_list()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TemplateLayout":
        data = dict(data)
        if "seal_reference" in data and isinstance(data["seal_reference"], list):
            data["seal_reference"] = Box.from_list(data["seal_reference"])
        if "signature_reference" in data and isinstance(
            data["signature_reference"], list
        ):
            data["signature_reference"] = Box.from_list(data["signature_reference"])
        return cls(**data)


@dataclass
class Config:
    """All configurable detection / generation parameters."""

    seed: int = 20261204
    width: int = 900
    height: int = 1200

    # Fixed grid (32 rows x 24 cols -> 37.5px square cells at 900x1200).
    grid_rows: int = 32
    grid_cols: int = 24
    hog_orientations: int = 9
    hog_cells: int = 2

    # Training.
    train_epochs: int = 260
    learning_rate: float = 0.02
    l2_weight: float = 2e-4
    decision_threshold: float = 0.5
    min_detection_score: float = 0.45
    shape_vote_gate: float = 0.40
    strong_shape_vote: float = 0.72
    seal_shape_vote_gate: float = 0.80
    seal_ring_floor: float = 0.55
    signature_presence_radius_px: float = 210.0

    # Per-class dual heatmap thresholds (independently processed).
    heat_high: dict[str, float] = field(
        default_factory=lambda: {"seal": 0.60, "signature": 0.56}
    )
    heat_low: dict[str, float] = field(
        default_factory=lambda: {"seal": 0.32, "signature": 0.30}
    )
    min_component_cells: int = 2
    heat_smooth_kernel: int = 3
    heat_smooth_passes: int = 1
    heat_robust_quantile: float = 1.0

    # Candidate scoring fusion weights (peak / area / prior+margin).
    score_weights: dict[str, float] = field(
        default_factory=lambda: {"peak": 0.35, "area": 0.25, "prior": 0.40}
    )

    # Domain priors used by generation and candidate scoring.
    seal_diameter_range: tuple[int, int] = (120, 200)
    seal_aspect_range: tuple[float, float] = (0.82, 1.22)
    signature_aspect_range: tuple[float, float] = (1.55, 6.0)
    signature_width_range: tuple[int, int] = (220, 460)
    signature_height_range: tuple[int, int] = (80, 230)

    # Dedup / conflict thresholds.
    dedup_iou: float = 0.30
    dedup_containment: float = 0.72
    conflict_iou: float = 0.35
    conflict_containment: float = 0.60
    iou_accept: float = 0.50

    # Image processing.
    ink_threshold: int = 170
    text_dark_threshold: int = 160
    edge_threshold: float = 0.12

    template: TemplateLayout = field(default_factory=TemplateLayout)

    def heat_thresholds(self, class_name: str) -> tuple[float, float]:
        return (
            float(self.heat_high[class_name]),
            float(self.heat_low[class_name]),
        )

    def feature_fingerprint(self) -> str:
        payload = {
            "width": self.width,
            "height": self.height,
            "grid_rows": self.grid_rows,
            "grid_cols": self.grid_cols,
            "hog_orientations": self.hog_orientations,
            "hog_cells": self.hog_cells,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[
            :16
        ]

    def detection_fingerprint(self) -> str:
        """Hash of every parameter that can change candidate output."""
        payload = {
            "grid": [self.grid_rows, self.grid_cols],
            "hog": [self.hog_orientations, self.hog_cells],
            "heat_high": dict(self.heat_high),
            "heat_low": dict(self.heat_low),
            "min_component_cells": self.min_component_cells,
            "score_weights": dict(self.score_weights),
            "seal_diameter_range": list(self.seal_diameter_range),
            "seal_aspect_range": list(self.seal_aspect_range),
            "signature_aspect_range": list(self.signature_aspect_range),
            "signature_width_range": list(self.signature_width_range),
            "signature_height_range": list(self.signature_height_range),
            "dedup_iou": self.dedup_iou,
            "dedup_containment": self.dedup_containment,
            "conflict_iou": self.conflict_iou,
            "conflict_containment": self.conflict_containment,
            "ink_threshold": self.ink_threshold,
            "template": self.template.to_dict(),
        }
        blob = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["seal_diameter_range"] = list(self.seal_diameter_range)
        data["seal_aspect_range"] = list(self.seal_aspect_range)
        data["signature_aspect_range"] = list(self.signature_aspect_range)
        data["signature_width_range"] = list(self.signature_width_range)
        data["signature_height_range"] = list(self.signature_height_range)
        data["template"] = self.template.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        data = dict(data)
        template_data = data.pop("template", None)
        tuple_keys = [
            "seal_diameter_range",
            "seal_aspect_range",
            "signature_aspect_range",
            "signature_width_range",
            "signature_height_range",
        ]
        for key in tuple_keys:
            if key in data and data[key] is not None:
                data[key] = tuple(data[key])
        if template_data is not None:
            data["template"] = TemplateLayout.from_dict(template_data)
        known = {f.name for f in cls.__dataclass_fields__.values()}
        data = {k: v for k, v in data.items() if k in known}
        return cls(**data)

    def with_overrides(self, **overrides: Any) -> "Config":
        return replace(self, **overrides)


def save_config(config: Config, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_config(path: str | Path) -> Config:
    return Config.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
