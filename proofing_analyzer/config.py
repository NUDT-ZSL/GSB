"""Configuration objects shared by the generator, loader and analyzer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class LoaderConfig:
    """Controls frame ordering and the nearest-frame time grid."""

    expected_interval_s: float = 20.0
    min_interval_s: float = 10.0
    max_interval_s: float = 30.0
    max_nearest_gap_s: float = 60.0
    background_frames: int = 5


@dataclass
class SegmentationConfig:
    """Thresholds used by the background-difference change detector."""

    diff_threshold: float = 16.0
    border_margin_px: int = 12
    glare_value_threshold: float = 225.0
    glare_saturation_threshold: float = 0.16
    min_component_pixels: int = 12
    open_kernel: int = 3
    close_kernel: int = 3


@dataclass
class StageConfig:
    """Rule thresholds for four proofing stages and review generation."""

    not_proofed_area: float = 0.012
    proofing_area: float = 0.018
    complete_area: float = 0.055
    overproof_area: float = 0.050
    stable_bbox_rate: float = 0.0018
    growth_bbox_rate: float = 0.0040
    collapse_bbox_rate: float = -0.0035
    roughness_rise: float = 0.075
    crack_cutoff: float = 0.38
    confidence_cutoff: float = 0.58
    trend_window: int = 7
    review_window_frames: int = 3


@dataclass
class AnalyzerConfig:
    loader: LoaderConfig = field(default_factory=LoaderConfig)
    segmentation: SegmentationConfig = field(default_factory=SegmentationConfig)
    stage: StageConfig = field(default_factory=StageConfig)
    detector_version: str = "proofing-rules-v1"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GeneratorConfig:
    """Parameters for the deterministic synthetic proofing sequence."""

    seed: int = 20261208
    batch_id: str = "B001"
    frame_count: int = 140
    interval_s: float = 20.0
    width: int = 320
    height: int = 240
    not_proofed_end: int = 24
    proofing_end: int = 84
    complete_end: int = 112
    environment_version: str = "env-2026-12-08-v1"
    start_iso: str = "2026-12-08T05:00:00+08:00"
    inject_loader_anomalies: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
