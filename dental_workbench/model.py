from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .bspline import evaluate_curve, principal_curvatures, surface_derivatives
from .errors import BusinessError


EDGE_NAMES = ("u_min", "u_max", "v_min", "v_max")


@dataclass
class BoundaryCurve:
    edge: str
    degree: int
    knots: np.ndarray
    control_points: np.ndarray

    def evaluate(self, t: float | np.ndarray) -> np.ndarray:
        return evaluate_curve(self.control_points, self.knots, self.degree, t)

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge": self.edge,
            "degree": int(self.degree),
            "knots": self.knots.tolist(),
            "control_points": self.control_points.tolist(),
        }


@dataclass
class SurfacePatch:
    patch_id: str
    control_points: np.ndarray
    degree_u: int
    degree_v: int
    knot_u: np.ndarray
    knot_v: np.ndarray
    boundaries: dict[str, BoundaryCurve]
    neighbors: dict[str, str] = field(default_factory=dict)
    role: str = "crown"
    contact_points: list[dict[str, Any]] = field(default_factory=list)
    contact_neighbor_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    version: int = 0

    @property
    def control_shape(self) -> tuple[int, int]:
        return int(self.control_points.shape[0]), int(self.control_points.shape[1])

    def evaluate(self, u: float, v: float, derivatives: bool = False):
        self.validate_parameter("u", u)
        self.validate_parameter("v", v)
        values = surface_derivatives(
            self.control_points,
            self.knot_u,
            self.knot_v,
            self.degree_u,
            self.degree_v,
            float(u),
            float(v),
        )
        return values if derivatives else values[0]

    def curvature(self, u: float, v: float):
        values = self.evaluate(u, v, derivatives=True)
        return principal_curvatures(*values[1:])

    def validate_parameter(self, name: str, value: float) -> None:
        if name not in {"u", "v"}:
            raise ValueError(f"unknown parameter {name}")
        if not np.isfinite(value) or value < 0.0 or value > 1.0:
            raise BusinessError(
                code="E_PARA",
                message=f"parameter {name} is outside the patch domain",
                patch_id=self.patch_id,
                field=name,
                allowed=[0.0, 1.0],
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "patch_id": self.patch_id,
            "control_shape": list(self.control_shape),
            "control_points": self.control_points.tolist(),
            "degree_u": self.degree_u,
            "degree_v": self.degree_v,
            "knot_u": self.knot_u.tolist(),
            "knot_v": self.knot_v.tolist(),
            "boundaries": {name: curve.to_dict() for name, curve in self.boundaries.items()},
            "neighbors": dict(sorted(self.neighbors.items())),
            "role": self.role,
            "contact_points": self.contact_points,
            "contact_neighbor_id": self.contact_neighbor_id,
            "metadata": self.metadata,
            "version": self.version,
        }


@dataclass
class DentalModel:
    seed: int
    scenario: str
    patches: dict[str, SurfacePatch]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def crown_patches(self) -> list[SurfacePatch]:
        return [p for p in self.patches.values() if p.role == "crown"]

    def neighbor_ids(self, patch_id: str) -> list[str]:
        patch = self.patches[patch_id]
        return sorted(set(patch.neighbors.values()))

    def dependency_set(self, patch_id: str) -> list[str]:
        """The edited patch plus its directly adjacent patches, deterministic."""
        if patch_id not in self.patches:
            raise BusinessError(
                "E_SURF", "unknown edited patch", patch_id=patch_id, field="patch_id"
            )
        candidates = {patch_id, *self.neighbor_ids(patch_id)}
        return sorted(candidates)


@dataclass(frozen=True)
class MeshParameters:
    max_chord_error: float = 0.022
    curvature_density_cap: float = 64.0
    min_level: int = 3
    max_level: int = 6
    contact_gap_threshold: float = 0.20
    contact_cell_size_limit: float = 0.24
    numeric_noise_tolerance: float = 0.002
    seam_consistency_tolerance: float = 1.0e-9
    interior_consistency_tolerance: float = 1.0e-8
    level_consistency_tolerance: int = 0
    chord_consistency_tolerance: float = 1.0e-10

    def validate(self) -> None:
        if self.max_chord_error <= 0.0:
            raise BusinessError(
                "E_PARA",
                "max_chord_error must be positive",
                field="max_chord_error",
                allowed=[0.0, float("inf")],
            )
        if self.curvature_density_cap <= 0.0:
            raise BusinessError(
                "E_PARA",
                "curvature_density_cap must be positive",
                field="curvature_density_cap",
                allowed=[0.0, float("inf")],
            )
        if self.min_level < 0 or self.max_level < self.min_level:
            raise BusinessError(
                "E_PARA",
                "subdivision levels must satisfy 0 <= min_level <= max_level",
                field="min_level/max_level",
                allowed=[0, self.max_level],
            )
        if self.contact_gap_threshold < 0.0:
            raise BusinessError(
                "E_PARA",
                "contact_gap_threshold must be non-negative",
                field="contact_gap_threshold",
                allowed=[0.0, float("inf")],
            )
        if self.contact_cell_size_limit <= 0.0:
            raise BusinessError(
                "E_PARA",
                "contact_cell_size_limit must be positive",
                field="contact_cell_size_limit",
                allowed=[0.0, float("inf")],
            )

    def to_dict(self) -> dict[str, float | int]:
        return {
            "max_chord_error": self.max_chord_error,
            "curvature_density_cap": self.curvature_density_cap,
            "min_level": self.min_level,
            "max_level": self.max_level,
            "contact_gap_threshold": self.contact_gap_threshold,
            "contact_cell_size_limit": self.contact_cell_size_limit,
            "numeric_noise_tolerance": self.numeric_noise_tolerance,
            "seam_consistency_tolerance": self.seam_consistency_tolerance,
            "interior_consistency_tolerance": self.interior_consistency_tolerance,
            "level_consistency_tolerance": self.level_consistency_tolerance,
            "chord_consistency_tolerance": self.chord_consistency_tolerance,
        }
