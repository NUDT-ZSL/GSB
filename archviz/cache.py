"""Irradiance cache entries and a position-hashed nearest-entry lookup."""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .geometry import GBuffer, Geometry
from .indirect import _seed_mix, evaluate_indirect_irradiance
from .scene import Scene


@dataclass
class CacheEntry:
    entry_id: int
    view_id: str
    x: int
    y: int
    position: np.ndarray
    normal: np.ndarray
    mesh_id: str
    material_id: str
    irradiance: np.ndarray
    seed: int

    def fingerprint(self) -> bytes:
        return np.asarray(self.irradiance, dtype="<f8").tobytes()

    def to_dict(self) -> dict:
        return {
            "id": self.entry_id,
            "view_id": self.view_id,
            "pixel": [self.x, self.y],
            "position": [round(float(value), 8) for value in self.position],
            "normal": [round(float(value), 8) for value in self.normal],
            "mesh_id": self.mesh_id,
            "material_id": self.material_id,
            "irradiance": [round(float(value), 8) for value in self.irradiance],
            "seed": self.seed,
        }


class CacheEntrySet:
    """Spatial hash with strict distance and normal-angle reuse thresholds."""

    def __init__(
        self,
        entries: Iterable[CacheEntry],
        radius: float,
        normal_degrees: float,
    ):
        self.entries = list(entries)
        self.radius = float(radius)
        self.cell_size = max(self.radius, 1e-4)
        self.normal_cosine = float(np.cos(np.deg2rad(normal_degrees)))
        self.buckets: dict[tuple[str, int, int, int], list[int]] = {}
        for index, entry in enumerate(self.entries):
            key = self._key_tuple(entry.view_id, entry.position)
            self.buckets.setdefault(key, []).append(index)

    def _key_tuple(self, view_id: str, position: np.ndarray) -> tuple[str, int, int, int]:
        cell = np.floor(position / self.cell_size).astype(np.int64)
        return (view_id, int(cell[0]), int(cell[1]), int(cell[2]))

    def query(
        self,
        view_id: str,
        position: np.ndarray,
        normal: np.ndarray,
    ) -> tuple[CacheEntry | None, float]:
        base = np.floor(position / self.cell_size).astype(np.int64)
        best_entry: CacheEntry | None = None
        best_score = np.inf
        radius_squared = self.radius * self.radius
        for dz in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    key = (view_id, int(base[0] + dx), int(base[1] + dy), int(base[2] + dz))
                    for index in self.buckets.get(key, ()):
                        entry = self.entries[index]
                        offset = entry.position - position
                        distance_squared = float(np.dot(offset, offset))
                        if distance_squared > radius_squared:
                            continue
                        cosine = float(np.dot(entry.normal, normal))
                        if cosine < self.normal_cosine:
                            continue
                        score = distance_squared + (1.0 - cosine) * self.radius * self.radius
                        if score < best_score - 1e-15:
                            best_score = score
                            best_entry = entry
        return best_entry, float(np.sqrt(max(best_score, 0.0)))

    def to_dict(self) -> dict:
        return {
            "count": len(self.entries),
            "cell_size": self.cell_size,
            "radius": self.radius,
            "normal_degrees": float(np.rad2deg(np.arccos(self.normal_cosine))),
            "bucket_count": len(self.buckets),
            "entries": [entry.to_dict() for entry in self.entries],
        }


def build_cache_entries(
    scene: Scene,
    geometry: Geometry,
    gbuffers: dict[str, GBuffer],
    mesh_ids: list[str],
) -> CacheEntrySet:
    entries: list[CacheEntry] = []
    next_id = 0
    stride = max(1, int(scene.cache_stride))
    for view_id, gbuffer in gbuffers.items():
        view_seed = int(zlib.crc32(view_id.encode("utf-8")) & 0xFFFFFFFF)
        ys, xs = np.mgrid[0 : gbuffer.height : stride, 0 : gbuffer.width : stride]
        hit = gbuffer.hit[ys, xs]
        if not np.any(hit):
            continue
        ys = ys[hit]
        xs = xs[hit]
        positions = gbuffer.position[ys, xs]
        normals = gbuffer.normal[ys, xs]
        mesh_indices = gbuffer.mesh_index[ys, xs]
        materials = gbuffer.material_index[ys, xs]
        seeds = np.array(
            [
                _seed_mix(scene.seed, view_seed, int(y), int(x), 0xCACE)
                for y, x in zip(ys, xs)
            ],
            dtype=np.int64,
        )
        irradiance = evaluate_indirect_irradiance(
            scene,
            geometry,
            positions,
            normals,
            seeds,
            scene.cache_directions,
        )
        for local_index in range(len(xs)):
            mesh_index = int(mesh_indices[local_index])
            material_index = int(materials[local_index])
            entries.append(
                CacheEntry(
                    entry_id=next_id,
                    view_id=view_id,
                    x=int(xs[local_index]),
                    y=int(ys[local_index]),
                    position=positions[local_index].copy(),
                    normal=normals[local_index].copy(),
                    mesh_id=mesh_ids[mesh_index],
                    material_id=geometry.material_ids[material_index],
                    irradiance=irradiance[local_index].copy(),
                    seed=int(seeds[local_index]),
                )
            )
            next_id += 1
    return CacheEntrySet(
        entries,
        radius=scene.cache_radius,
        normal_degrees=scene.cache_normal_degrees,
    )
