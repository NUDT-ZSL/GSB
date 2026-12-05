from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Tuple


@dataclass
class PipelineConfig:
    seed: int = 1008
    layer_height: float = 0.5
    layer_origin: float = 0.0
    voxel_size: float = 0.08
    downsample_xy: float = 0.14
    neighbor_radius: float = 0.28
    min_voxel_points: int = 4
    min_layer_points: int = 90
    sparse_keep_prob: float = 0.08
    normal_angle_tol_deg: float = 50.0
    normal_flip_angle_deg: float = 55.0
    tolerance: float = 0.10
    overhang_threshold: float = 0.60
    layer_gap_tolerance: float = 0.10
    lookback_layers: int = 3
    truncation: float = 0.32
    ray_spacing: float = 0.105
    ray_max_steps: int = 90
    ray_hit_eps: float = 0.024
    ray_min_step: float = 0.012
    ray_max_advance: float = 0.20
    max_triangle_edge: float = 0.36
    camera_distance: float = 14.0
    camera_azimuths: Tuple[float, ...] = (0, 45, 90, 135, 180, 225, 270, 315)
    camera_elevations: Tuple[float, ...] = (18, 12, 22, 16, 20, 14, 24, 10)
    view_weights: Tuple[float, ...] = (1.00, 0.92, 0.96, 0.90, 1.00, 0.92, 0.96, 0.90)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PipelineConfig":
        known = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
        for tuple_key in ("camera_azimuths", "camera_elevations", "view_weights"):
            if tuple_key in known and known[tuple_key] is not None:
                known[tuple_key] = tuple(float(x) for x in known[tuple_key])
        return cls(**known)

    @property
    def config_signature(self) -> str:
        import hashlib
        import json

        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
