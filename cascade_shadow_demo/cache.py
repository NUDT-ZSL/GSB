"""Deterministic content-addressed cache for cascade shadow depth maps."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import AppConfig
from .cascade import CascadeRow, SplitPlan
from .light import LightCascade
from .scene import Scene


def scene_fingerprint(scene: Scene) -> str:
    digest = hashlib.sha256()
    digest.update(scene.generator_version.encode("utf-8"))
    digest.update(str(scene.seed).encode("ascii"))
    for mesh in scene.meshes:
        digest.update(np.ascontiguousarray(mesh.vertices).tobytes())
        digest.update(np.ascontiguousarray(mesh.faces).tobytes())
    return digest.hexdigest()


def cascade_cache_key(
    config: AppConfig,
    scene: Scene,
    frame_index: int,
    row: CascadeRow,
    light: LightCascade,
    resolution: int,
) -> str:
    payload: dict[str, Any] = {
        "raster_version": config.raster_version,
        "scene_fingerprint": scene_fingerprint(scene),
        "seed": scene.seed,
        "generator_version": scene.generator_version,
        "frame_index": frame_index,
        "cascade_id": row.cascade_id,
        "camera_depth_range": [row.near_depth, row.far_depth],
        "frame_fov_y_deg": scene.track.frames[frame_index].fov_y_deg,
        "light_direction": list(config.light.direction),
        "light_fit_margin": config.light.fit_margin,
        "light_distance": config.light.light_distance,
        "light_basis_eye": light.basis.eye.tolist(),
        "ortho_bounds": [light.left, light.right, light.bottom, light.top, light.side],
        "resolution": int(resolution),
        "render_width": config.render.width,
        "render_height": config.render.height,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


@dataclass
class CacheEntry:
    key: str
    cascade_id: int
    resolution: int
    depth_map: np.ndarray


@dataclass
class CascadeCache:
    entries: dict[str, CacheEntry] = field(default_factory=dict)
    rerasterized: list[int] = field(default_factory=list)
    reused: list[int] = field(default_factory=list)

    def get(self, key: str) -> CacheEntry | None:
        return self.entries.get(key)

    def put(self, entry: CacheEntry) -> None:
        self.entries[entry.key] = entry

    def record(self, cascade_id: int, key: str, resolution: int, depth_map: np.ndarray, reused: bool) -> None:
        if reused:
            self.reused.append(cascade_id)
        else:
            self.rerasterized.append(cascade_id)
            self.put(CacheEntry(key=key, cascade_id=cascade_id, resolution=resolution, depth_map=depth_map))

    def manifest(self) -> list[dict[str, Any]]:
        return [
            {
                "key": entry.key,
                "cascade_id": entry.cascade_id,
                "resolution": entry.resolution,
                "array": f"shadow_maps/cascade_{entry.cascade_id}_depth.npy",
            }
            for entry in self.entries.values()
        ]

    @classmethod
    def from_output_dir(cls, output_dir: str | Path) -> "CascadeCache":
        target = Path(output_dir)
        manifest_path = target / "cache_manifest.json"
        cache = cls()
        if not manifest_path.exists():
            return cache
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        for item in manifest.get("entries", []):
            array_path = target / item["array"]
            if not array_path.exists():
                continue
            depth_map = np.load(array_path, allow_pickle=False)
            cache.put(
                CacheEntry(
                    key=str(item["key"]),
                    cascade_id=int(item["cascade_id"]),
                    resolution=int(item["resolution"]),
                    depth_map=depth_map,
                )
            )
        return cache

    def stats(self) -> dict[str, Any]:
        return {
            "rerasterized_cascades": sorted(set(self.rerasterized)),
            "reused_cascades": sorted(set(self.reused)),
            "rasterization_events": len(self.rerasterized),
            "cache_entries": len(self.entries),
        }
