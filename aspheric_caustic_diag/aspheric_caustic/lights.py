"""Area-light geometry and small-angle projected footprints."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

import numpy as np


@dataclass
class LightSet:
    ids: list[str]
    positions: np.ndarray
    normals: np.ndarray
    axis_u: np.ndarray
    axis_v: np.ndarray
    sizes: np.ndarray
    intensity: np.ndarray

    @property
    def count(self) -> int:
        return len(self.ids)

    def index(self, light_id: str) -> int:
        try:
            return self.ids.index(light_id)
        except ValueError as exc:
            raise KeyError(light_id) from exc

    def as_dict(self) -> dict[str, Any]:
        return {
            "ids": self.ids,
            "positions": self.positions.astype(float).tolist(),
            "normals": self.normals.astype(float).tolist(),
            "axis_u": self.axis_u.astype(float).tolist(),
            "axis_v": self.axis_v.astype(float).tolist(),
            "sizes": self.sizes.astype(float).tolist(),
            "intensity": self.intensity.astype(float).tolist(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LightSet":
        return cls(
            ids=list(data["ids"]),
            positions=np.asarray(data["positions"], dtype=np.float64),
            normals=np.asarray(data["normals"], dtype=np.float64),
            axis_u=np.asarray(data["axis_u"], dtype=np.float64),
            axis_v=np.asarray(data["axis_v"], dtype=np.float64),
            sizes=np.asarray(data["sizes"], dtype=np.float64),
            intensity=np.asarray(data["intensity"], dtype=np.float64),
        )

    def with_light(self, index: int) -> "LightSet":
        return LightSet(
            ids=[self.ids[index]],
            positions=self.positions[index : index + 1].copy(),
            normals=self.normals[index : index + 1].copy(),
            axis_u=self.axis_u[index : index + 1].copy(),
            axis_v=self.axis_v[index : index + 1].copy(),
            sizes=self.sizes[index : index + 1].copy(),
            intensity=self.intensity[index : index + 1].copy(),
        )

    def changed(
        self,
        index: int,
        delta: tuple[float, float, float] = (0.0, 0.0, 0.0),
        intensity_delta: float = 0.0,
        new_intensity: float | None = None,
    ) -> "LightSet":
        positions = self.positions.copy()
        intensity = self.intensity.copy()
        positions[index] = positions[index] + np.asarray(delta, dtype=np.float64)
        if new_intensity is not None:
            intensity[index] = float(new_intensity)
        else:
            intensity[index] = max(0.0, intensity[index] + float(intensity_delta))
        return LightSet(
            ids=list(self.ids),
            positions=positions,
            normals=self.normals.copy(),
            axis_u=self.axis_u.copy(),
            axis_v=self.axis_v.copy(),
            sizes=self.sizes.copy(),
            intensity=intensity,
        )

    def hash_bytes(self) -> bytes:
        payload = {
            "ids": self.ids,
            "positions": np.round(self.positions, 12).tolist(),
            "normals": np.round(self.normals, 12).tolist(),
            "axis_u": np.round(self.axis_u, 12).tolist(),
            "axis_v": np.round(self.axis_v, 12).tolist(),
            "sizes": np.round(self.sizes, 12).tolist(),
            "intensity": np.round(self.intensity, 12).tolist(),
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def generate_light_set(seed: int = 20261206) -> LightSet:
    """Two deterministic concentric rings of modest area lights."""

    rng = np.random.default_rng(seed + 101)
    ids: list[str] = []
    positions: list[list[float]] = []
    normals: list[list[float]] = []
    axis_u: list[list[float]] = []
    axis_v: list[list[float]] = []
    sizes: list[list[float]] = []
    intensity: list[float] = []

    rings = ((16, 1.36, 1.50), (8, 0.82, 1.80))
    counter = 1
    for ring_count, radius, height in rings:
        phase = 0.0 if ring_count == 16 else 0.19
        for k in range(ring_count):
            angle = phase + 2.0 * np.pi * k / ring_count
            x = radius * float(np.cos(angle))
            y = radius * float(np.sin(angle))
            z = height + 0.035 * float(np.cos(2.0 * angle))
            ids.append(f"L{counter:02d}")
            positions.append([x, y, z])
            normals.append([0.0, 0.0, -1.0])
            axis_u.append([1.0, 0.0, 0.0])
            axis_v.append([0.0, 1.0, 0.0])
            width = 0.28 + 0.05 * float(rng.uniform())
            height_size = 0.24 + 0.05 * float(rng.uniform())
            sizes.append([width, height_size])
            intensity.append(0.55 + 0.12 * (counter % 5) + 0.18 * float(rng.uniform()))
            counter += 1

    return LightSet(
        ids=ids,
        positions=np.asarray(positions, dtype=np.float64),
        normals=np.asarray(normals, dtype=np.float64),
        axis_u=np.asarray(axis_u, dtype=np.float64),
        axis_v=np.asarray(axis_v, dtype=np.float64),
        sizes=np.asarray(sizes, dtype=np.float64),
        intensity=np.asarray(intensity, dtype=np.float64),
    )


def projected_light_terms(
    points: np.ndarray,
    reflected: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    lights: LightSet,
) -> dict[str, np.ndarray]:
    """Project lamps into each pixel's reflected-direction tangent frame.

    The returned center and half extents are small-angle angular coordinates.
    They form the projected area-light footprint used by both Monte Carlo hits
    and the closed-form Gaussian reference.
    """

    shape = points.shape[:-1]
    n_lights = lights.count
    cx = np.zeros(shape + (n_lights,), dtype=np.float64)
    cy = np.zeros_like(cx)
    hx = np.zeros_like(cx)
    hy = np.zeros_like(cx)
    front = np.zeros(shape + (n_lights,), dtype=bool)
    distance = np.zeros_like(cx)
    for j in range(n_lights):
        vector = lights.positions[j][None, None, :] - points
        dist = np.linalg.norm(vector, axis=-1)
        safe_dist = np.maximum(dist, 1e-9)
        direction = vector / safe_dist[..., None]
        cx[..., j] = np.sum(direction * e1, axis=-1)
        cy[..., j] = np.sum(direction * e2, axis=-1)
        half_u = 0.5 * lights.sizes[j, 0]
        half_v = 0.5 * lights.sizes[j, 1]
        hx[..., j] = (
            np.abs(np.sum(lights.axis_u[j] * e1, axis=-1)) * half_u
            + np.abs(np.sum(lights.axis_v[j] * e1, axis=-1)) * half_v
        ) / safe_dist
        hy[..., j] = (
            np.abs(np.sum(lights.axis_u[j] * e2, axis=-1)) * half_u
            + np.abs(np.sum(lights.axis_v[j] * e2, axis=-1)) * half_v
        ) / safe_dist
        front[..., j] = np.sum(direction * reflected, axis=-1) > 0.03
        distance[..., j] = dist
    return {"cx": cx, "cy": cy, "hx": hx, "hy": hy, "front": front, "distance": distance}


def single_light_terms(
    points: np.ndarray,
    reflected: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    light_index: int,
    lights: LightSet,
) -> dict[str, np.ndarray]:
    terms = projected_light_terms(points, reflected, e1, e2, lights)
    return {key: value[..., light_index] for key, value in terms.items()}
