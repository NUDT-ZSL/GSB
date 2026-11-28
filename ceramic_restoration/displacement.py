from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import SOURCE_LABELS
from .io import load_displacement_map, read_json
from .mesh import Mesh, vertex_normals
from .stitching import StitchedResult
from .util import sha256_bytes


class DisplacementMapSet:
    def __init__(self, directory: str | Path, manifest: dict | None = None):
        self.directory = Path(directory)
        self.manifest = manifest or read_json(self.directory / "displacement_manifest.json")
        self.maps: dict[int, np.ndarray] = {}
        for resolution, descriptor in self.manifest["maps"].items():
            self.maps[int(resolution)] = load_displacement_map(self.directory, descriptor)

    @property
    def resolutions(self) -> list[int]:
        return sorted(self.maps)

    def values(self, resolution: int) -> np.ndarray:
        if int(resolution) not in self.maps:
            raise KeyError(
                f"displacement resolution {resolution} unavailable; have {self.resolutions}"
            )
        return self.maps[int(resolution)]

    def sample(self, resolution: int, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        values = self.values(resolution)
        height, width = values.shape
        u = np.mod(np.asarray(u, dtype=np.float64), 1.0)
        v = np.clip(np.asarray(v, dtype=np.float64), 0.0, 1.0)
        x = u * width - 0.5
        y = v * height - 0.5
        x0 = np.floor(x).astype(np.int64)
        y0 = np.floor(y).astype(np.int64)
        fx = x - x0
        fy = y - y0
        x0 %= width
        x1 = (x0 + 1) % width
        y0 = np.clip(y0, 0, height - 1)
        y1 = np.clip(y0 + 1, 0, height - 1)
        return (
            values[y0, x0] * (1.0 - fx) * (1.0 - fy)
            + values[y0, x1] * fx * (1.0 - fy)
            + values[y1, x0] * (1.0 - fx) * fy
            + values[y1, x1] * fx * fy
        )


@dataclass
class RegionDisplacement:
    region_id: str
    vertex_indices: np.ndarray
    boundary_vertex_indices: np.ndarray
    operation_sequence: list[str]
    sources: list[dict]
    source_layers: list[np.ndarray]
    raw_values: np.ndarray
    final_values: np.ndarray
    original_values: np.ndarray
    boundary_band_ratio: np.ndarray
    stats: dict[str, Any]
    patch_source_kind: str = "symmetry_mapping"
    source_label: str = ""

    def record(self) -> dict:
        return {
            "region_id": self.region_id,
            "patch_source_kind": self.patch_source_kind,
            "patch_source_label": SOURCE_LABELS.get(
                self.patch_source_kind, self.patch_source_kind
            ),
            "displacement_source_kinds": [
                source["source_kind"] for source in self.sources
            ],
            "operation_sequence": self.operation_sequence,
            "operation_display_sequence": [
                {"operation_id": operation, "source_label": SOURCE_LABELS.get(source_kind, source_kind)}
                for operation, source_kind in zip(
                    self.operation_sequence,
                    [source["source_kind"] for source in self.sources],
                )
            ],
            "sources": self.sources,
            "vertex_count": int(len(self.vertex_indices)),
            "boundary_vertex_count": int(len(self.boundary_vertex_indices)),
            "stats": self.stats,
            "source_label": self.source_label,
            "composition": "ordered: symmetry/texture blend toward layer; manual layer is additive",
        }


@dataclass
class DisplacementResult:
    displaced_mesh: Mesh
    final_displacement: np.ndarray
    original_displacement: np.ndarray
    normals: np.ndarray
    base_mesh: StitchedResult
    regions: dict[str, RegionDisplacement]
    baseline_params: dict
    uv: np.ndarray
    metadata: dict = field(default_factory=dict)

    def region_records(self) -> list[dict]:
        return [self.regions[key].record() for key in sorted(self.regions)]


def vertex_uv(vertices: np.ndarray, z_min: float, z_max: float) -> np.ndarray:
    vertices = np.asarray(vertices, dtype=np.float64)
    u = (np.arctan2(vertices[:, 1], vertices[:, 0]) / (2.0 * np.pi) + 0.5) % 1.0
    span = max(float(z_max - z_min), 1.0e-12)
    v = np.clip((vertices[:, 2] - z_min) / span, 0.0, 1.0)
    return np.column_stack([u, v])


def _source_uv(
    uv: np.ndarray,
    params: dict,
) -> tuple[np.ndarray, np.ndarray]:
    scale = np.asarray(params.get("uv_scale", [1.0, 1.0]), dtype=np.float64)
    offset = np.asarray(params.get("uv_offset", [0.0, 0.0]), dtype=np.float64)
    u = uv[:, 0] * scale[0] + offset[0]
    v = uv[:, 1] * scale[1] + offset[1]
    if params.get("mirror_u", False):
        u = 1.0 - u
    return np.mod(u, 1.0), np.clip(v, 0.0, 1.0)


def _stats(values: np.ndarray) -> dict:
    values = np.asarray(values, dtype=np.float64)
    if values.size == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "std": 0.0, "rms": 0.0}
    return {
        "min": float(values.min()),
        "max": float(values.max()),
        "mean": float(values.mean()),
        "std": float(values.std()),
        "rms": float(np.sqrt(np.mean(values**2))),
    }


def _compute_layer_field(
    uv: np.ndarray,
    source: dict,
    maps: DisplacementMapSet,
) -> np.ndarray:
    resolution = int(source["map_resolution"])
    u, v = _source_uv(uv, source)
    return float(source.get("scale", 1.0)) * maps.sample(resolution, u, v)


def _compose_region(
    uv: np.ndarray,
    sources: list[dict],
    maps: DisplacementMapSet,
) -> tuple[np.ndarray, list[np.ndarray], list[dict]]:
    current = np.zeros(len(uv), dtype=np.float64)
    layers: list[np.ndarray] = []
    source_records: list[dict] = []
    for sequence, source in enumerate(sources):
        kind = source["source_kind"]
        if kind not in SOURCE_LABELS:
            raise ValueError(f"unsupported displacement source kind: {kind}")
        layer = _compute_layer_field(uv, source, maps)
        alpha = float(source.get("alpha", 1.0))
        before = current.copy()
        if kind in {"symmetry_mapping", "texture_reference"}:
            current = (1.0 - alpha) * current + alpha * layer
            operation = "blend_toward_layer"
        elif kind == "manual_adjust":
            current = current + alpha * layer
            operation = "add_layer"
        else:
            raise ValueError(kind)
        layers.append(layer)
        source_records.append(
            {
                "sequence": sequence,
                "operation_id": source.get("operation_id", f"op-{sequence}"),
                "source_kind": kind,
                "source_label": SOURCE_LABELS[kind],
                "map_resolution": int(source["map_resolution"]),
                "scale": float(source.get("scale", 1.0)),
                "alpha": alpha,
                "uv_offset": list(source.get("uv_offset", [0.0, 0.0])),
                "uv_scale": list(source.get("uv_scale", [1.0, 1.0])),
                "mirror_u": bool(source.get("mirror_u", False)),
                "note": source.get("note", ""),
                "composition_operation": operation,
                "layer_stats": _stats(layer),
                "composed_stats_after": _stats(current),
                "composed_change_rms": float(np.sqrt(np.mean((current - before) ** 2))),
                "parameters_sha256": sha256_bytes(
                    np.asarray(
                        [
                            int(source["map_resolution"]),
                            float(source.get("scale", 1.0)),
                            alpha,
                            *map(float, source.get("uv_offset", [0.0, 0.0])),
                            *map(float, source.get("uv_scale", [1.0, 1.0])),
                            float(bool(source.get("mirror_u", False))),
                        ],
                        dtype=np.float64,
                    ).tobytes()
                ),
            }
        )
    return current, layers, source_records


def compute_displacements(
    stitched: StitchedResult,
    maps: DisplacementMapSet,
    config: dict,
    *,
    sample_z_range: tuple[float, float] | None = None,
) -> DisplacementResult:
    mesh = stitched.mesh
    if sample_z_range is None:
        sample_z_range = (float(mesh.vertices[:, 2].min()), float(mesh.vertices[:, 2].max()))
    uv = vertex_uv(mesh.vertices, sample_z_range[0], sample_z_range[1])
    baseline = config["displacement"]["baseline"]
    original_displacement = _compute_layer_field(uv, baseline, maps)
    final_displacement = original_displacement.copy()
    regions: dict[str, RegionDisplacement] = {}
    boundary_blend = float(config["stitching"].get("boundary_blend", 0.75))
    source_fields: dict[str, list[dict]] = {}

    for region_id in sorted(config["regions"]):
        region_cfg = config["regions"][region_id]
        if region_id not in stitched.region_vertex_indices:
            continue
        vertex_indices = stitched.region_vertex_indices[region_id]
        sources = list(region_cfg.get("displacement_sources", []))
        raw_values, layers, source_records = _compose_region(uv[vertex_indices], sources, maps)
        band_ratio = stitched.boundary_band_ratio[vertex_indices]
        blend_weight = np.clip(boundary_blend * band_ratio, 0.0, 1.0)
        original_values = original_displacement[vertex_indices]
        blended = (1.0 - blend_weight) * raw_values + blend_weight * original_values
        final_displacement[vertex_indices] = blended

        patch = next(patch for patch in stitched.patches if patch.region_id == region_id)
        boundary_global = patch.boundary_global_indices
        region_stats = {
            "raw_min": float(raw_values.min()),
            "raw_max": float(raw_values.max()),
            "raw_mean": float(raw_values.mean()),
            "raw_std": float(raw_values.std()),
            "final_min": float(blended.min()),
            "final_max": float(blended.max()),
            "final_mean": float(blended.mean()),
            "final_std": float(blended.std()),
            "final_peak_to_peak": float(blended.max() - blended.min()),
            "boundary_raw_min": float(raw_values[: len(patch.boundary_local_indices)].min()),
            "boundary_raw_max": float(raw_values[: len(patch.boundary_local_indices)].max()),
            "boundary_original_min": float(original_values[: len(patch.boundary_local_indices)].min()),
            "boundary_original_max": float(original_values[: len(patch.boundary_local_indices)].max()),
            "boundary_blend_weight_max": float(blend_weight.max()) if len(blend_weight) else 0.0,
        }
        region_sources = []
        for record, layer_values, source in zip(source_records, layers, sources):
            row = dict(record)
            row["layer_values_sha256"] = sha256_bytes(
                np.ascontiguousarray(layer_values, dtype=np.float32).tobytes()
            )
            row["layer_min"] = float(layer_values.min())
            row["layer_max"] = float(layer_values.max())
            row["parameters"] = source
            if source_values := source.get("values_file"):
                row["values_file"] = source_values
            region_sources.append(row)
        source_fields[region_id] = region_sources
        operation_sequence = [
            source.get("operation_id", f"op-{index}") for index, source in enumerate(sources)
        ]
        regions[region_id] = RegionDisplacement(
            region_id=region_id,
            vertex_indices=vertex_indices,
            boundary_vertex_indices=boundary_global,
            operation_sequence=operation_sequence,
            sources=region_sources,
            source_layers=layers,
            raw_values=raw_values,
            final_values=blended,
            original_values=original_values,
            boundary_band_ratio=band_ratio,
            stats=region_stats,
            patch_source_kind=patch.source_kind,
            source_label=SOURCE_LABELS.get(patch.source_kind, patch.source_kind),
        )

    displaced_vertices = mesh.vertices + final_displacement[:, None] * vertex_normals(
        mesh.vertices, mesh.faces
    )
    displaced_mesh = Mesh(
        displaced_vertices,
        mesh.faces.copy(),
        mesh.face_regions.copy(),
        name="displaced_complete",
    )
    normals = vertex_normals(displaced_mesh.vertices, displaced_mesh.faces)
    return DisplacementResult(
        displaced_mesh=displaced_mesh,
        final_displacement=final_displacement,
        original_displacement=original_displacement,
        normals=normals,
        base_mesh=stitched,
        regions=regions,
        baseline_params=dict(baseline),
        uv=uv,
        metadata={
            "baseline_source_kind": baseline["source_kind"],
            "baseline_map_resolution": int(baseline["map_resolution"]),
            "region_count": len(regions),
            "source_layers": source_fields,
            "displacement_unit": "scene units (interpreted as metres for the sample)",
            "boundary_blend": boundary_blend,
        },
    )


def _build_region_from_scratch(
    stitched: StitchedResult,
    maps: DisplacementMapSet,
    config: dict,
    *,
    region_id: str,
    uv: np.ndarray,
    original_displacement: np.ndarray,
) -> RegionDisplacement:
    region_cfg = config["regions"][region_id]
    vertex_indices = stitched.region_vertex_indices[region_id]
    sources = list(region_cfg.get("displacement_sources", []))
    raw_values, layers, source_records = _compose_region(uv[vertex_indices], sources, maps)
    boundary_blend = float(config["stitching"].get("boundary_blend", 0.75))
    band_ratio = stitched.boundary_band_ratio[vertex_indices]
    blend_weight = np.clip(boundary_blend * band_ratio, 0.0, 1.0)
    original_values = original_displacement[vertex_indices]
    blended = (1.0 - blend_weight) * raw_values + blend_weight * original_values
    patch = next(patch for patch in stitched.patches if patch.region_id == region_id)
    region_stats = {
        "raw_min": float(raw_values.min()),
        "raw_max": float(raw_values.max()),
        "raw_mean": float(raw_values.mean()),
        "raw_std": float(raw_values.std()),
        "final_min": float(blended.min()),
        "final_max": float(blended.max()),
        "final_mean": float(blended.mean()),
        "final_std": float(blended.std()),
        "final_peak_to_peak": float(blended.max() - blended.min()),
        "boundary_raw_min": float(raw_values[: len(patch.boundary_local_indices)].min()),
        "boundary_raw_max": float(raw_values[: len(patch.boundary_local_indices)].max()),
        "boundary_original_min": float(original_values[: len(patch.boundary_local_indices)].min()),
        "boundary_original_max": float(original_values[: len(patch.boundary_local_indices)].max()),
        "boundary_blend_weight_max": float(blend_weight.max()) if len(blend_weight) else 0.0,
    }
    region_sources = []
    for record, layer_values, source in zip(source_records, layers, sources):
        row = dict(record)
        row["layer_values_sha256"] = sha256_bytes(
            np.ascontiguousarray(layer_values, dtype=np.float32).tobytes()
        )
        row["layer_min"] = float(layer_values.min())
        row["layer_max"] = float(layer_values.max())
        row["parameters"] = source
        region_sources.append(row)
    operation_sequence = [
        source.get("operation_id", f"op-{index}") for index, source in enumerate(sources)
    ]
    return RegionDisplacement(
        region_id=region_id,
        vertex_indices=vertex_indices,
        boundary_vertex_indices=patch.boundary_global_indices,
        operation_sequence=operation_sequence,
        sources=region_sources,
        source_layers=layers,
        raw_values=raw_values,
        final_values=blended,
        original_values=original_values,
        boundary_band_ratio=band_ratio,
        stats=region_stats,
        patch_source_kind=patch.source_kind,
        source_label=SOURCE_LABELS.get(patch.source_kind, patch.source_kind),
    )


def compute_displacements_partial(
    stitched: StitchedResult,
    maps: DisplacementMapSet,
    config: dict,
    previous: DisplacementResult,
    affected_regions: set[str],
    *,
    sample_z_range: tuple[float, float] | None = None,
) -> tuple[DisplacementResult, list[str]]:
    mesh = stitched.mesh
    if sample_z_range is None:
        sample_z_range = (float(mesh.vertices[:, 2].min()), float(mesh.vertices[:, 2].max()))
    uv = vertex_uv(mesh.vertices, sample_z_range[0], sample_z_range[1])
    baseline = config["displacement"]["baseline"]
    original_displacement = _compute_layer_field(uv, baseline, maps)
    final_displacement = original_displacement.copy()
    regions: dict[str, RegionDisplacement] = {}
    recomputed: list[str] = []
    for region_id in sorted(config["regions"]):
        if region_id not in stitched.region_vertex_indices:
            continue
        previous_region = previous.regions.get(region_id)
        same_indices = (
            previous_region is not None
            and np.array_equal(
                previous_region.vertex_indices,
                stitched.region_vertex_indices[region_id],
            )
        )
        if region_id not in affected_regions and same_indices:
            region = previous_region
            regions[region_id] = region
            final_displacement[region.vertex_indices] = region.final_values
            continue
        region = _build_region_from_scratch(
            stitched,
            maps,
            config,
            region_id=region_id,
            uv=uv,
            original_displacement=original_displacement,
        )
        regions[region_id] = region
        final_displacement[region.vertex_indices] = region.final_values
        recomputed.append(region_id)

    displaced_vertices = mesh.vertices + final_displacement[:, None] * vertex_normals(
        mesh.vertices, mesh.faces
    )
    displaced_mesh = Mesh(
        displaced_vertices,
        mesh.faces.copy(),
        mesh.face_regions.copy(),
        name="displaced_complete",
    )
    normals = vertex_normals(displaced_mesh.vertices, displaced_mesh.faces)
    return (
        DisplacementResult(
            displaced_mesh=displaced_mesh,
            final_displacement=final_displacement,
            original_displacement=original_displacement,
            normals=normals,
            base_mesh=stitched,
            regions=regions,
            baseline_params=dict(baseline),
            uv=uv,
            metadata={
                "baseline_source_kind": baseline["source_kind"],
                "baseline_map_resolution": int(baseline["map_resolution"]),
                "region_count": len(regions),
                "source_layers": {
                    key: region.sources for key, region in regions.items()
                },
                "displacement_unit": "scene units (interpreted as metres for the sample)",
                "boundary_blend": float(config["stitching"].get("boundary_blend", 0.75)),
                "recomputed_regions": sorted(recomputed),
                "reused_regions": sorted(set(regions) - set(recomputed)),
            },
        ),
        sorted(recomputed),
    )
