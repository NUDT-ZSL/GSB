from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


@dataclass
class FrameRecord:
    frame_id: str
    index: int
    image: np.ndarray
    valid_mask: np.ndarray
    station_map: np.ndarray
    lateral_map: np.ndarray
    iri_m_per_km: float
    offset_px: int
    gt_orientation: np.ndarray
    gt_confidence: np.ndarray
    gt_channel: np.ndarray
    boundary_mask: np.ndarray = field(init=False)
    direction: np.ndarray = field(init=False)
    confidence: np.ndarray = field(init=False)
    support_confidence: np.ndarray = field(init=False)
    direction_source: np.ndarray = field(init=False)
    corrected_direction: np.ndarray = field(init=False)
    direction_replaced: np.ndarray = field(init=False)
    replaced_from: np.ndarray = field(init=False)
    repaired: np.ndarray = field(init=False)
    seam_ratio: np.ndarray = field(init=False)
    seam_mask: np.ndarray = field(init=False)
    seam_jump: np.ndarray = field(init=False)
    seam_before_mean_ratio: float = 0.0
    seam_before_mean_jump: float = 0.0
    seam_after_mean_jump: float = 0.0
    seam_jump_reduction_fraction: float = 0.0
    replacement_count: int = 0

    def __post_init__(self) -> None:
        shape = self.image.shape
        self.boundary_mask = np.zeros(shape, dtype=bool)
        self.direction = np.zeros(shape, dtype=np.float32)
        self.confidence = np.zeros(shape, dtype=np.float32)
        self.support_confidence = np.zeros(shape, dtype=np.float32)
        self.direction_source = np.zeros(shape, dtype=np.uint8)
        self.corrected_direction = self.direction.copy()
        self.direction_replaced = np.zeros(shape, dtype=bool)
        self.replaced_from = np.full(shape, np.nan, dtype=np.float32)
        self.repaired = self.image.astype(np.float32) / 255.0
        self.seam_ratio = np.zeros(shape, dtype=np.float32)
        self.seam_mask = np.zeros(shape, dtype=bool)
        self.seam_jump = np.zeros(shape, dtype=np.float32)

    @property
    def missing_mask(self) -> np.ndarray:
        return ~self.valid_mask

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def station_start(self) -> float:
        return float(self.station_map[0])

    @property
    def station_end(self) -> float:
        return float(self.station_map[-1])


@dataclass
class SampleData:
    root: Path
    manifest: dict[str, Any]
    band: np.ndarray
    occlusion_mask: np.ndarray
    gt_orientation: np.ndarray
    gt_confidence: np.ndarray
    gt_patch: np.ndarray
    gt_crack: np.ndarray
    masks: np.ndarray
    trajectory: np.ndarray
    smoothness: np.ndarray
    frames: list[FrameRecord]

    @property
    def seed(self) -> int:
        return int(self.manifest["seed"])

    @property
    def px_per_m(self) -> float:
        return float(self.manifest["band"]["px_per_m"])

    @property
    def frame_width(self) -> int:
        return int(self.manifest["frame"]["width"])


@dataclass
class AnalysisParameters:
    confidence_threshold: float = 0.30
    edge_tolerance_deg: float = 18.0
    diffusion_strength: float = 1.0
    seam_ratio_threshold: float = 0.45
    tensor_radius: int = 13

    def key(self) -> tuple[float, float, float, float, int]:
        return (
            round(float(self.confidence_threshold), 6),
            round(float(self.edge_tolerance_deg), 6),
            round(float(self.diffusion_strength), 6),
            round(float(self.seam_ratio_threshold), 6),
            int(self.tensor_radius),
        )

    def as_dict(self) -> dict[str, float | int]:
        return {
            "confidence_threshold": float(self.confidence_threshold),
            "edge_tolerance_deg": float(self.edge_tolerance_deg),
            "diffusion_strength": float(self.diffusion_strength),
            "seam_ratio_threshold": float(self.seam_ratio_threshold),
            "tensor_radius": int(self.tensor_radius),
        }
