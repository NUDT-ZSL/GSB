from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


BLEND_MODES = ("normal", "multiply", "screen", "add")

BLEND_MODE_LABELS = {
    "normal": "正常",
    "multiply": "正片叠底",
    "screen": "滤色",
    "add": "加色",
}


@dataclass
class Layer:
    layer_id: str
    name: str
    category: str
    blend_mode: str
    opacity: float
    pixels: np.ndarray

    def __post_init__(self) -> None:
        if self.blend_mode not in BLEND_MODES:
            raise ValueError(f"Unsupported blend mode: {self.blend_mode}")
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError(f"Opacity out of range for {self.layer_id}: {self.opacity}")
        if self.pixels.ndim != 3 or self.pixels.shape[2] != 4:
            raise ValueError(f"{self.layer_id} must be an HxWx4 RGBA array")
        if self.pixels.dtype != np.float32:
            self.pixels = self.pixels.astype(np.float32)
        if not np.isfinite(self.pixels).all():
            raise ValueError(f"{self.layer_id} contains non-finite pixels")

    def public_dict(self, index: int) -> dict[str, Any]:
        alpha = self.pixels[:, :, 3]
        return {
            "index": index,
            "layer_id": self.layer_id,
            "name": self.name,
            "category": self.category,
            "blend_mode": self.blend_mode,
            "blend_mode_label": BLEND_MODE_LABELS[self.blend_mode],
            "opacity": round(float(self.opacity), 8),
            "alpha_channel": {
                "min": round(float(alpha.min()), 8),
                "max": round(float(alpha.max()), 8),
                "mean": round(float(alpha.mean()), 8),
                "nonzero_pixels": int(np.count_nonzero(alpha > 1e-7)),
                "semi_transparent_pixels": int(
                    np.count_nonzero((alpha > 1e-7) & (alpha < 1.0 - 1e-7))
                ),
            },
        }

    def copy(self) -> "Layer":
        return Layer(
            layer_id=self.layer_id,
            name=self.name,
            category=self.category,
            blend_mode=self.blend_mode,
            opacity=self.opacity,
            pixels=self.pixels.copy(),
        )


@dataclass
class TextRegion:
    region_id: str
    label: str
    rect: tuple[int, int, int, int]
    text: str
    color: tuple[float, float, float]
    font_size: int

    def public_dict(self) -> dict[str, Any]:
        x, y, width, height = self.rect
        return {
            "region_id": self.region_id,
            "label": self.label,
            "rect": {"x": x, "y": y, "width": width, "height": height},
            "text": self.text,
            "color": list(self.color),
            "font_size": self.font_size,
        }


@dataclass
class ChapterProject:
    seed: int
    chapter: int
    chapter_id: str
    branch_name: str
    width: int
    height: int
    layers: list[Layer]
    foreground_mask: np.ndarray
    foreground_outline: np.ndarray
    text_regions: list[TextRegion]
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Project dimensions must be positive")
        if not self.layers:
            raise ValueError("Project must contain at least one layer")
        if self.foreground_mask.shape != (self.height, self.width):
            raise ValueError("Foreground mask has the wrong shape")
        if self.foreground_outline.shape != (self.height, self.width):
            raise ValueError("Foreground outline has the wrong shape")
        ids = [layer.layer_id for layer in self.layers]
        if len(ids) != len(set(ids)):
            raise ValueError("Layer ids must be unique")
        for layer in self.layers:
            if layer.pixels.shape[:2] != (self.height, self.width):
                raise ValueError(f"Layer {layer.layer_id} has the wrong shape")

    @property
    def shape(self) -> tuple[int, int]:
        return self.height, self.width

    def layer_index(self, layer_id: str) -> int:
        for index, layer in enumerate(self.layers):
            if layer.layer_id == layer_id:
                return index
        raise KeyError(f"Unknown layer: {layer_id}")

    def layer(self, layer_id: str) -> Layer:
        return self.layers[self.layer_index(layer_id)]

    def copy(self) -> "ChapterProject":
        return ChapterProject(
            seed=self.seed,
            chapter=self.chapter,
            chapter_id=self.chapter_id,
            branch_name=self.branch_name,
            width=self.width,
            height=self.height,
            layers=[layer.copy() for layer in self.layers],
            foreground_mask=self.foreground_mask.copy(),
            foreground_outline=self.foreground_outline.copy(),
            text_regions=list(self.text_regions),
            metadata=dict(self.metadata),
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "chapter": self.chapter,
            "chapter_id": self.chapter_id,
            "branch_name": self.branch_name,
            "width": self.width,
            "height": self.height,
            "layer_order": [layer.layer_id for layer in self.layers],
            "layers": [layer.public_dict(i) for i, layer in enumerate(self.layers)],
            "foreground_truth": {
                "mask_pixels": int(np.count_nonzero(self.foreground_mask)),
                "outline_pixels": int(np.count_nonzero(self.foreground_outline)),
            },
            "text_regions": [region.public_dict() for region in self.text_regions],
            "metadata": self.metadata,
        }

