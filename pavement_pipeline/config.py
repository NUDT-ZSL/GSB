from __future__ import annotations

from dataclasses import dataclass, asdict

from .io_utils import sha256_json


@dataclass(frozen=True)
class PipelineConfig:
    search_radius: int = 6
    blend_half_width: int = 10
    metric_band_width: int = 10
    variance_window: int = 5
    brightness_tolerance: float = 4.5
    variance_tolerance: float = 8.0
    artifact_threshold: float = 2.0
    detection_threshold: float = 24.0
    detection_contrast_sigma: float = 4.0
    detection_window: int = 7
    min_damage_area: int = 10
    mask_dilation: int = 0
    min_global_recall: float = 0.55
    min_global_iou: float = 0.45
    max_global_false_discovery_rate: float = 0.45
    min_seam_damage_recall: float = 0.40
    max_seam_false_discovery_rate: float = 0.45
    max_seam_false_pixels: int = 40

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def fingerprint(self) -> str:
        return sha256_json(self.to_dict())
