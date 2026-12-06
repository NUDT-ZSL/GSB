"""Per-pixel depth peeling of transparent coating interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .geometry import camera_rays, deduplicate_hits, intersect_triangles
from .models import Layer, Scene


@dataclass(frozen=True)
class Fragment:
    depth: float
    layer_id: int
    opacity: float
    kind: str
    interface_id: str
    source: str
    triangle_index: int

    @property
    def sort_key(self) -> tuple[float, int, int, str, int]:
        # Depth is always primary. Layer/interface/triangle only break exact ties.
        kind_rank = 0 if self.kind == "coating" else 1
        return (
            float(self.depth),
            int(self.layer_id),
            kind_rank,
            self.interface_id,
            int(self.triangle_index),
        )

    @property
    def display_sort_key(self) -> str:
        return (
            f"{self.depth:.12e}|L{self.layer_id}|{self.kind}|"
            f"{self.interface_id}|T{self.triangle_index}"
        )

    @property
    def quantized_key(self) -> tuple[int, int, str, int, str]:
        return (
            int(round(self.depth * 1_000_000_000_000.0)),
            int(self.layer_id),
            self.interface_id,
            int(self.triangle_index),
            self.kind,
        )


@dataclass(frozen=True)
class FragmentTable:
    width: int
    height: int
    pixels: tuple[tuple[Fragment, ...], ...]
    layer_ids: tuple[int, ...]

    def __iter__(self):
        return iter(self.pixels)

    def __len__(self) -> int:
        return len(self.pixels)

    def at(self, u: int, v: int) -> tuple[Fragment, ...]:
        return self.pixels[v * self.width + u]

    def stats(self) -> dict:
        duplicate_pixels = 0
        per_layer: dict[int, dict] = {
            layer_id: {
                "fragment_count": 0,
                "pixel_count": 0,
                "depth_min": None,
                "depth_max": None,
            }
            for layer_id in self.layer_ids
        }
        substrate_fragments = 0
        max_fragments = 0
        min_fragments = None
        for pixel in self.pixels:
            max_fragments = max(max_fragments, len(pixel))
            min_fragments = len(pixel) if min_fragments is None else min(min_fragments, len(pixel))
            keys = [f.quantized_key for f in pixel]
            if len(keys) != len(set(keys)):
                duplicate_pixels += 1
            seen_layers: set[int] = set()
            for f in pixel:
                if f.kind == "substrate":
                    substrate_fragments += 1
                    continue
                info = per_layer[f.layer_id]
                info["fragment_count"] += 1
                seen_layers.add(f.layer_id)
                info["depth_min"] = (
                    f.depth if info["depth_min"] is None else min(info["depth_min"], f.depth)
                )
                info["depth_max"] = (
                    f.depth if info["depth_max"] is None else max(info["depth_max"], f.depth)
                )
            for layer_id in seen_layers:
                per_layer[layer_id]["pixel_count"] += 1
        return {
            "pixel_count": len(self.pixels),
            "fragment_count": sum(len(p) for p in self.pixels),
            "coating_fragment_count": sum(
                sum(f.kind == "coating" for f in p) for p in self.pixels
            ),
            "substrate_fragment_count": substrate_fragments,
            "fragments_per_pixel_min": min_fragments,
            "fragments_per_pixel_max": max_fragments,
            "duplicate_sort_key_pixel_count": duplicate_pixels,
            "per_layer": {str(k): v for k, v in per_layer.items()},
        }

    def layer_depth_array(self) -> tuple[np.ndarray, np.ndarray]:
        """Return depth and triangle arrays with shape (H, W, L), NaN when absent."""
        index = {layer_id: i for i, layer_id in enumerate(self.layer_ids)}
        depth = np.full((self.height, self.width, len(index)), np.nan, dtype=np.float64)
        triangle = np.full((self.height, self.width, len(index)), -1, dtype=np.int64)
        for p, (v, u) in enumerate(
            ((v, u) for v in range(self.height) for u in range(self.width))
        ):
            for f in self.pixels[p]:
                if f.kind != "coating":
                    continue
                li = index[f.layer_id]
                depth[v, u, li] = f.depth
                triangle[v, u, li] = f.triangle_index
        return depth, triangle

    def substrate_depth_array(self) -> np.ndarray:
        out = np.full((self.height, self.width), np.nan, dtype=np.float64)
        for p, (v, u) in enumerate(
            ((v, u) for v in range(self.height) for u in range(self.width))
        ):
            for f in self.pixels[p]:
                if f.kind == "substrate":
                    out[v, u] = f.depth
                    break
        return out


@dataclass(frozen=True)
class PeelResult:
    table: FragmentTable
    rays: np.ndarray
    rays_source: str = "camera_pose"


def _layer_fragments(
    layer: Layer,
    origin: np.ndarray,
    direction: np.ndarray,
) -> list[Fragment]:
    hit_t, hit_tri, _ = intersect_triangles(
        origin, direction, layer.mesh.vertices, layer.mesh.triangles
    )
    hit_t, hit_tri = deduplicate_hits(hit_t, hit_tri)
    return [
        Fragment(
            depth=float(t),
            layer_id=int(layer.layer_id),
            opacity=float(layer.opacity),
            kind="coating",
            interface_id=layer.mesh.interface_id,
            source=layer.mesh.source,
            triangle_index=int(tri),
        )
        for t, tri in zip(hit_t, hit_tri, strict=True)
    ]


def peel_scene(scene: Scene) -> PeelResult:
    """Peel all coating interfaces and the terminal substrate for every pixel."""
    rays, basis = camera_rays(scene.camera)
    width = scene.camera.width
    height = scene.camera.height
    pixels: list[tuple[Fragment, ...]] = []
    layer_ids = tuple(layer.layer_id for layer in scene.layers)
    origin = scene.camera.position
    dir_z = rays[:, :, 2]
    pit = np.asarray(scene.pit_depth, dtype=np.float64)
    if pit.shape != (height, width):
        raise ValueError("pit depth field must match camera image dimensions")

    for v in range(height):
        for u in range(width):
            origin_ray = origin
            direction = rays[v, u]
            fragments: list[Fragment] = []
            for layer in scene.layers:
                fragments.extend(_layer_fragments(layer, origin_ray, direction))

            sub_t, sub_tri, _ = intersect_triangles(
                origin_ray,
                direction,
                scene.substrate.vertices,
                scene.substrate.triangles,
            )
            if sub_t.size:
                nearest = int(np.argmin(sub_t))
                base_t = float(sub_t[nearest])
                depth_offset = float(pit[v, u]) / max(float(dir_z[v, u]), 1e-9)
                fragments.append(
                    Fragment(
                        depth=base_t + depth_offset,
                        layer_id=-1,
                        opacity=1.0,
                        kind="substrate",
                        interface_id=scene.substrate.interface_id,
                        source=scene.substrate.source,
                        triangle_index=int(sub_tri[nearest]),
                    )
                )

            fragments.sort(key=lambda f: f.sort_key)
            pixels.append(tuple(fragments))

    return PeelResult(
        table=FragmentTable(
            width=width,
            height=height,
            pixels=tuple(pixels),
            layer_ids=layer_ids,
        ),
        rays=rays,
    )


def prefix_fragment_table(
    table: FragmentTable, allowed_layer_ids: Iterable[int]
) -> FragmentTable:
    """Drop coating layers outside a prefix while retaining the terminal substrate."""
    allowed = set(int(x) for x in allowed_layer_ids)
    pixels = tuple(
        tuple(
            f for f in pixel if f.kind == "substrate" or f.layer_id in allowed
        )
        for pixel in table.pixels
    )
    return FragmentTable(
        width=table.width,
        height=table.height,
        pixels=pixels,
        layer_ids=tuple(sorted(allowed)),
    )
