"""Pipeline configuration and deterministic config hashing."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass
class PipelineConfig:
    # Anisotropic diffusion (main kernel: 8-neighbour centrally symmetric GS).
    anisotropy_ratio: float = 6.0       # conductivity along stroke / across boundary
    max_iterations: int = 20000
    convergence_tol: float = 1e-10      # max absolute update per sweep pair
    anchor_distance: float = 1.5        # skeleton source band (covers sub-pixel centreline kink)
    init_intra_value: str = "center"    # initial guess for intra holes

    # Hole classification thresholds.
    ring_radius: int = 3
    intra_inside_frac: float = 0.50
    intra_dmed_ratio: float = 0.85      # median(skeleton distance) / half_width
    intra_ring_coverage: float = 0.35
    background_like_depth: float = 0.08  # ring median depth <= bg + this => background-like

    # Stroke profile fitting (C - G*d) from observed sole-coverage pixels.
    fit_junction_exclude_radius: int = 7
    fit_min_pixels: int = 24
    source_attribution_max_residual: float = 0.03

    # Overlap judgment.
    side_band: int = 6
    edge_sample_delta: float = 2.0
    gradient_min_per_px: float = 0.008
    mean_score_scale: float = 0.05
    gradient_score_scale: float = 0.05

    # Reference cross-check and acceptance.
    reference_max_diff: float = 0.01
    reference_top_k: int = 12
    snapshot_canonical: bool = True

    def canonical_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    def config_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:16]

    @classmethod
    def from_dict(cls, data: dict | None) -> "PipelineConfig":
        if not data:
            return cls()
        known = {field for field in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_dict(self) -> dict:
        return asdict(self)
