"""Regular irradiance probe lattice with trilinear and degraded reconstruction."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import Geometry, points_inside_geometry
from .indirect import _seed_mix, evaluate_indirect_irradiance
from .scene import Scene


@dataclass
class ProbeInterpolation:
    irradiance: np.ndarray
    weights: np.ndarray
    probe_ids: np.ndarray
    method: str


class ProbeGrid:
    def __init__(self, scene: Scene, geometry: Geometry):
        self.scene = scene
        self.spacing = float(scene.probe_spacing)
        bounds_min, bounds_max = scene.bounds()
        extent = np.maximum(bounds_max - bounds_min, 0.0)
        # Cell centres avoid placing an entire lattice layer on wall/floor
        # triangulation boundaries, where parity has no stable inside/outside.
        dims = np.maximum(np.floor(extent / self.spacing).astype(np.int64), 1)
        self.origin = bounds_min + self.spacing * 0.5
        self.dims = tuple(int(value) for value in dims)
        self.positions = np.empty((*self.dims, 3), dtype=np.float64)
        for iz in range(self.dims[2]):
            for iy in range(self.dims[1]):
                for ix in range(self.dims[0]):
                    self.positions[ix, iy, iz] = self.origin + self.spacing * np.array(
                        [ix, iy, iz]
                    )
        flat_positions = self.positions.reshape(-1, 3)
        inside = points_inside_geometry(geometry, flat_positions)
        self.valid = (~inside).reshape(self.dims)
        self.irradiance = np.full((*self.dims, 3), np.nan, dtype=np.float64)
        self.seeds = np.zeros(self.dims, dtype=np.int64)
        valid_indices = np.argwhere(self.valid)
        if len(valid_indices) > 0:
            selected_positions = np.array(
                [self.positions[tuple(index)] for index in valid_indices],
                dtype=np.float64,
            )
            seeds = np.array(
                [
                    _seed_mix(
                        scene.seed,
                        int(index[0]),
                        int(index[1]),
                        int(index[2]),
                        0x900BE,
                    )
                    for index in valid_indices
                ],
                dtype=np.int64,
            )
            values = evaluate_indirect_irradiance(
                scene,
                geometry,
                selected_positions,
                np.tile(np.array([0.0, 1.0, 0.0]), (len(valid_indices), 1)),
                seeds,
                scene.probe_directions,
            )
            for local_index, index in enumerate(valid_indices):
                self.irradiance[tuple(index)] = values[local_index]
                self.seeds[tuple(index)] = seeds[local_index]
        self.valid_flat = np.argwhere(self.valid.reshape(-1))
        self.flat_positions = flat_positions
        self._flat_index = lambda index: (
            (index[0] * self.dims[1] + index[1]) * self.dims[2] + index[2]
        )

    def _corner_data(
        self, base: np.ndarray, fraction: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, list[tuple[int, int, int]]]:
        indices: list[tuple[int, int, int]] = []
        weights = np.zeros(8, dtype=np.float64)
        cursor = 0
        for dz in (0, 1):
            wz = fraction[2] if dz else 1.0 - fraction[2]
            for dy in (0, 1):
                wy = fraction[1] if dy else 1.0 - fraction[1]
                for dx in (0, 1):
                    wx = fraction[0] if dx else 1.0 - fraction[0]
                    indices.append(
                        (
                            int(np.clip(base[0] + dx, 0, self.dims[0] - 1)),
                            int(np.clip(base[1] + dy, 0, self.dims[1] - 1)),
                            int(np.clip(base[2] + dz, 0, self.dims[2] - 1)),
                        )
                    )
                    weights[cursor] = wx * wy * wz
                    cursor += 1
        return self.flat_positions[[self._flat_index(i) for i in indices]], weights, indices

    def interpolate(self, point: np.ndarray) -> ProbeInterpolation:
        point = np.asarray(point, dtype=np.float64)
        if np.prod(self.dims) == 1:
            if self.valid.reshape(-1)[0]:
                return ProbeInterpolation(
                    self.irradiance.reshape(-1, 3)[0].copy(),
                    np.ones(1),
                    np.array([0], dtype=np.int64),
                    "single-probe",
                )
            return ProbeInterpolation(
                np.pi * self.scene.environment_radiance,
                np.ones(1),
                np.array([-1], dtype=np.int64),
                "environment-fallback",
            )

        coordinate = (point - self.origin) / self.spacing
        base = np.floor(coordinate).astype(np.int64)
        for axis in range(3):
            if self.dims[axis] <= 1:
                base[axis] = 0
            else:
                base[axis] = int(np.clip(base[axis], 0, self.dims[axis] - 2))
        fraction = coordinate - base
        for axis in range(3):
            if self.dims[axis] <= 1:
                fraction[axis] = 0.0
            else:
                fraction[axis] = float(np.clip(fraction[axis], 0.0, 1.0))

        corner_positions, trilinear_weights, corner_indices = self._corner_data(
            base, fraction
        )
        corner_valid = np.array([self.valid[index] for index in corner_indices])
        if np.all(corner_valid):
            values = np.array([self.irradiance[index] for index in corner_indices])
            total = float(trilinear_weights.sum())
            if total <= 1e-15:
                trilinear_weights[:] = 1.0 / 8.0
            else:
                trilinear_weights /= total
            return ProbeInterpolation(
                np.einsum("i,ij->j", trilinear_weights, values),
                trilinear_weights,
                np.array(
                    [self._flat_index(index) for index in corner_indices],
                    dtype=np.int64,
                ),
                "trilinear",
            )

        # Degrade to nearest legal probes around the invalid corner cell.
        selected: list[int] = []
        selected_positions: list[np.ndarray] = []
        max_radius = max(self.dims)
        for search_radius in range(1, max_radius + 1):
            for iz in range(
                max(0, int(base[2]) - search_radius),
                min(self.dims[2], int(base[2]) + 2 + search_radius),
            ):
                for iy in range(
                    max(0, int(base[1]) - search_radius),
                    min(self.dims[1], int(base[1]) + 2 + search_radius),
                ):
                    for ix in range(
                        max(0, int(base[0]) - search_radius),
                        min(self.dims[0], int(base[0]) + 2 + search_radius),
                    ):
                        if not self.valid[ix, iy, iz]:
                            continue
                        flat_id = self._flat_index((ix, iy, iz))
                        if flat_id in selected:
                            continue
                        selected.append(flat_id)
                        selected_positions.append(self.flat_positions[flat_id])
            if len(selected) >= 8:
                break
        if not selected:
            return ProbeInterpolation(
                np.pi * self.scene.environment_radiance,
                np.ones(1),
                np.array([-1], dtype=np.int64),
                "environment-fallback",
            )
        distances = np.array(
            [float(np.dot(pos - point, pos - point)) for pos in selected_positions]
        )
        order = np.lexsort((np.asarray(selected), distances))[:8]
        distances = distances[order]
        selected = [selected[index] for index in order]
        raw_weights = 1.0 / np.maximum(distances, 1e-10)
        raw_weights /= raw_weights.sum()
        values = self.irradiance.reshape(-1, 3)[selected]
        return ProbeInterpolation(
            np.einsum("i,ij->j", raw_weights, values),
            raw_weights,
            np.asarray(selected, dtype=np.int64),
            "nearest-legal",
        )

    def to_dict(self) -> dict:
        entries = []
        for ix in range(self.dims[0]):
            for iy in range(self.dims[1]):
                for iz in range(self.dims[2]):
                    index = (ix, iy, iz)
                    valid = bool(self.valid[index])
                    entries.append(
                        {
                            "index": [ix, iy, iz],
                            "position": [
                                round(float(v), 8) for v in self.positions[index]
                            ],
                            "valid": valid,
                            "irradiance": (
                                [
                                    round(float(v), 8)
                                    for v in self.irradiance[index]
                                ]
                                if valid
                                else None
                            ),
                        }
                    )
        return {
            "spacing": self.spacing,
            "origin": [round(float(v), 8) for v in self.origin],
            "dims": list(self.dims),
            "valid_count": int(self.valid.sum()),
            "invalid_count": int((~self.valid).sum()),
            "entries": entries,
        }
