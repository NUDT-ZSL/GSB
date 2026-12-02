from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class PlannerConfig:
    seed: int = 20261203
    fov_deg: float = 42.0
    aspect: float = 16.0 / 9.0
    fps: int = 30
    near: float = 0.035
    collision_depth: float = 0.14
    visibility_threshold: float = 0.85
    surface_samples_per_triangle: int = 5
    orbit_offset: float = 0.22
    candidate_azimuths: int = 32
    candidate_elevations_deg: tuple[float, ...] = (8.0, 28.0, 50.0, 72.0)
    raw_frames_per_segment: int = 8
    frames_per_segment: int = 24
    max_translation_speed: float = 3.0
    max_angular_speed_deg: float = 240.0
    max_camera_distance: float = 5.0

    def to_dict(self) -> dict:
        return asdict(self)
