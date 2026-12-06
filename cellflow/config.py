from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261207
    width: int = 400
    height: int = 260
    frames: int = 24
    bit_depth: int = 8

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0 or self.frames <= 0:
            raise ValueError("width, height and frames must be positive")
        if self.bit_depth not in (8, 16):
            raise ValueError("bit_depth must be 8 or 16")
        if self.seed < 0:
            raise ValueError("seed must be non-negative")

    @property
    def max_value(self) -> int:
        return (1 << self.bit_depth) - 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SegmentationConfig:
    background_sigma: float = 26.0
    smooth_sigma: float = 1.15
    min_area: int = 24
    component_min_area: int = 36
    evidence_floor: float = 0.06
    otsu_bias: float = 0.012
    threshold_scale: float = 1.0
    watershed_peak_ratio: float = 0.66
    watershed_min_peak_distance: float = 3.0
    watershed_peak_min_separation: float = 12.0
    watershed_seed_min_area: int = 2
    opening_size: int = 3

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TrackingConfig:
    iou_weight: float = 0.50
    displacement_weight: float = 0.30
    area_weight: float = 0.20
    cost_threshold: float = 0.68
    max_displacement: float = 28.0
    recovery_max_frame_delta: int = 4
    recovery_radius_base: float = 15.0
    recovery_radius_per_speed: float = 1.7
    recovery_radius_max: float = 28.0
    descriptor_distance_threshold: float = 0.25
    descriptor_history: int = 3
    division_overlap_ratio: float = 0.50
    division_max_center_distance: float = 34.0
    division_absorbed_iou_max: float = 0.45
    division_absorbed_area_change_min: float = 0.30
    boundary_margin: float = 30.0
    displacement_warning: float = 20.0

    def __post_init__(self) -> None:
        total = self.iou_weight + self.displacement_weight + self.area_weight
        if abs(total - 1.0) > 1e-9:
            raise ValueError("matching weights must sum to 1")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PipelineConfig:
    batch_version: str = "demo-v1"
    db_path: str = "data/cell_tracking.sqlite3"
    output_dir: str = "outputs/runs"
    sample_dir: str = "data/samples"
    generator: GeneratorConfig = field(default_factory=GeneratorConfig)
    segmentation: SegmentationConfig = field(default_factory=SegmentationConfig)
    tracking: TrackingConfig = field(default_factory=TrackingConfig)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_version": self.batch_version,
            "db_path": self.db_path,
            "output_dir": self.output_dir,
            "sample_dir": self.sample_dir,
            "generator": self.generator.to_dict(),
            "segmentation": self.segmentation.to_dict(),
            "tracking": self.tracking.to_dict(),
        }
