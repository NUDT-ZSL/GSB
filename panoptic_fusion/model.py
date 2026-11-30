"""Input and output data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .categories import Category


@dataclass(frozen=True)
class FrameSpec:
    index: int
    frame_id: str
    sequence_id: str
    image_path: Path
    instances_path: Path
    semantic_path: Path
    scores_path: Path | None
    semantic_categories: tuple[Any, ...] | None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class InstanceInput:
    source_instance_id: str
    category: Category
    score: float
    mask: np.ndarray
    order: int
    bbox: tuple[int, int, int, int] | None = None


@dataclass
class FrameInput:
    spec: FrameSpec
    width: int
    height: int
    probabilities: np.ndarray
    instances: list[InstanceInput]

    @property
    def pixel_count(self) -> int:
        return self.width * self.height
