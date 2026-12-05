from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import PipelineConfig
from .geometry import (
    SPARSE_Z_RANGES,
    camera_views,
    default_primitives,
    layer_count_for_zmax,
    layer_id_from_z,
    nearest_primitive,
    primitive_bounds,
    primitive_z_max,
    sample_primitive_points,
    slice_contours,
    sdf_gradient,
)
from .io_utils import ensure_directory, read_json, write_json


SAMPLE_ARRAYS = "sample_arrays.npz"
SAMPLE_MANIFEST = "sample_manifest.json"
CONTOURS_FILE = "contours.json"


def _manual_markers(layer_height: float) -> List[Dict[str, Any]]:
    return [
        {
            "marker_id": "DAN-GAP-01",
            "segment_id": "SUP-GAP",
            "kind": "layer_gap",
            "start_layer": int(layer_id_from_z(np.array(2.00), layer_height)),
            "end_layer": int(layer_id_from_z(np.array(2.90), layer_height)),
            "evidence_z": [2.00, 2.90],
            "rule": "consecutive support layer vertex spacing exceeds layer_height",
        },
        {
            "marker_id": "DAN-SHIFT-01",
            "segment_id": "SUP-SHIFT",
            "kind": "horizontal_offset",
            "start_layer": int(layer_id_from_z(np.array(2.90), layer_height)),
            "end_layer": int(layer_id_from_z(np.array(3.00), layer_height)),
            "measured_shift": 0.80,
            "rule": "adjacent support layer horizontal center shift exceeds overhang_threshold",
        },
        {
            "marker_id": "DAN-OVH-01",
            "segment_id": "OVH-A",
            "kind": "unsupported_overhang",
            "start_layer": int(layer_id_from_z(np.array(4.00), layer_height)),
            "end_layer": int(layer_id_from_z(np.array(4.60), layer_height)),
            "lookback_layers": 3,
            "free_region": {
                "x_min": 1.00,
                "x_max": 3.55,
                "y_min": -0.42,
                "y_max": 0.42,
                "z_min": 4.00,
                "z_max": 4.60,
            },
            "rule": "no support-column voxel in lookback layers below free overhang region",
        },
    ]


def build_sample(seed: int = 1008, layer_height: float = 0.5, sparse_keep_prob: float = 0.08,
                 point_density: float = 95.0) -> Dict[str, Any]:
    config = PipelineConfig(seed=seed, layer_height=layer_height)
    rng = np.random.default_rng(int(seed))
    primitives = default_primitives()

    point_blocks: List[np.ndarray] = []
    normal_blocks: List[np.ndarray] = []
    primitive_blocks: List[np.ndarray] = []
    for primitive_index, primitive in enumerate(primitives):
        points, reference_normals = sample_primitive_points(primitive, rng, density=point_density)
        point_blocks.append(points)
        normal_blocks.append(reference_normals)
        primitive_blocks.append(np.full(len(points), primitive_index, dtype=np.int64))

    points = np.vstack(point_blocks)
    reference_normals = np.vstack(normal_blocks)
    point_primitive = np.concatenate(primitive_blocks)
    z_upper = max(primitive_z_max(primitive) for primitive in primitives)
    points[:, 2] = np.clip(points[:, 2], 0.0, z_upper)
    point_layer = layer_id_from_z(points[:, 2], layer_height)

    sparse_mask = np.zeros(len(points), dtype=bool)
    sparse_intervals: List[List[int]] = []
    for z_min, z_max in SPARSE_Z_RANGES:
        sparse_mask |= (points[:, 2] >= z_min) & (points[:, 2] < z_max)
        sparse_intervals.append(
            [
                int(layer_id_from_z(np.array(z_min), layer_height)),
                int(layer_id_from_z(np.array(z_max - 1.0e-6), layer_height)),
            ]
        )

    keep = np.ones(len(points), dtype=bool)
    sparse_indices = np.flatnonzero(sparse_mask)
    keep_sparse = rng.random(len(sparse_indices)) < float(sparse_keep_prob)
    keep[sparse_indices] = keep_sparse

    points = points[keep]
    reference_normals = reference_normals[keep]
    point_primitive = point_primitive[keep]
    point_layer = point_layer[keep]
    sparse_mask = sparse_mask[keep]

    contours = slice_contours(primitives, layer_height)
    cameras = camera_views(config.camera_azimuths, config.camera_elevations, config.view_weights)
    bounds_min, bounds_max = primitive_bounds(primitives)
    bounds_min = bounds_min - 0.55
    bounds_max = bounds_max + 0.55

    truth_rng = np.random.default_rng(int(seed) + 20261206)
    truth_points = truth_rng.uniform(bounds_min, bounds_max, size=(1800, 3))
    truth_sdf, _, truth_primitive_index = nearest_primitive(truth_points, primitives)
    gradient_by_primitive = [sdf_gradient(primitive, truth_points) for primitive in primitives]
    truth_normals = np.stack(
        [gradient_by_primitive[int(index)][row] for row, index in enumerate(truth_primitive_index)]
    )

    layer_counts = {
        str(layer): int(np.sum(point_layer == layer))
        for layer in range(layer_count_for_zmax(float(bounds_max[2] - 0.55), layer_height))
    }
    manual_markers = _manual_markers(layer_height)
    manifest = {
        "generator": "am_layer_chain.sample.build_sample",
        "seed": int(seed),
        "layer_height": float(layer_height),
        "layer_origin": 0.0,
        "point_density": float(point_density),
        "sparse_keep_prob": float(sparse_keep_prob),
        "point_count": int(len(points)),
        "primitive_count": len(primitives),
        "layer_count": int(layer_count_for_zmax(max(primitive_z_max(p) for p in primitives), layer_height)),
        "sparse_z_ranges": [list(item) for item in SPARSE_Z_RANGES],
        "sparse_layer_intervals": sparse_intervals,
        "layer_point_counts": layer_counts,
        "primitives": primitives,
        "camera_views": cameras,
        "dangling_markers": manual_markers,
        "bounds_min": bounds_min.tolist(),
        "bounds_max": bounds_max.tolist(),
        "truth": {
            "points": SAMPLE_ARRAYS,
            "signed_distance": "truth_sdf",
            "normal": "truth_normals",
        },
    }

    return {
        "manifest": manifest,
        "points": points,
        "reference_normals": reference_normals,
        "point_layer": point_layer,
        "point_primitive": point_primitive,
        "sparse_mask": sparse_mask,
        "contours": contours,
        "primitives": primitives,
        "cameras": cameras,
        "bounds": (bounds_min, bounds_max),
        "truth_points": truth_points,
        "truth_sdf": truth_sdf,
        "truth_normals": truth_normals,
        "truth_primitive_index": truth_primitive_index,
    }


def write_sample(directory: Path | str, sample: Dict[str, Any]) -> Path:
    directory = ensure_directory(directory)
    write_json(directory / SAMPLE_MANIFEST, sample["manifest"])
    write_json(directory / CONTOURS_FILE, sample["contours"])
    np.savez_compressed(
        directory / SAMPLE_ARRAYS,
        points=sample["points"],
        reference_normals=sample["reference_normals"],
        point_layer=sample["point_layer"],
        point_primitive=sample["point_primitive"],
        sparse_mask=sample["sparse_mask"],
        truth_points=sample["truth_points"],
        truth_sdf=sample["truth_sdf"],
        truth_normals=sample["truth_normals"],
        truth_primitive_index=sample["truth_primitive_index"],
        bounds_min=sample["bounds"][0],
        bounds_max=sample["bounds"][1],
    )
    return directory


def generate_sample_directory(seed: int = 1008, layer_height: float = 0.5,
                              output: Path | str | None = None,
                              sparse_keep_prob: float = 0.08) -> Path:
    if output is None:
        output = Path("data") / f"sample_seed{seed}_h{layer_height:.3f}"
    sample = build_sample(seed=seed, layer_height=layer_height, sparse_keep_prob=sparse_keep_prob)
    return write_sample(output, sample)


def load_sample(directory: Path | str) -> Dict[str, Any]:
    directory = Path(directory)
    manifest = read_json(directory / SAMPLE_MANIFEST)
    contours = read_json(directory / CONTOURS_FILE)
    arrays = np.load(directory / SAMPLE_ARRAYS)
    return {
        "manifest": manifest,
        "points": arrays["points"],
        "reference_normals": arrays["reference_normals"],
        "point_layer": arrays["point_layer"],
        "point_primitive": arrays["point_primitive"],
        "sparse_mask": arrays["sparse_mask"],
        "contours": contours,
        "primitives": manifest["primitives"],
        "cameras": manifest["camera_views"],
        "bounds": (arrays["bounds_min"], arrays["bounds_max"]),
        "truth_points": arrays["truth_points"],
        "truth_sdf": arrays["truth_sdf"],
        "truth_normals": arrays["truth_normals"],
        "truth_primitive_index": arrays["truth_primitive_index"],
    }


def retarget_sample_layer_height(sample: Dict[str, Any], layer_height: float) -> Dict[str, Any]:
    """Rebuild layer-dependent contours/labels for a user-selected layer height."""

    sample["manifest"]["layer_height"] = float(layer_height)
    sample["contours"] = slice_contours(sample["primitives"], float(layer_height))
    z_max = max(primitive_z_max(primitive) for primitive in sample["primitives"])
    sample["manifest"]["layer_count"] = layer_count_for_zmax(z_max, float(layer_height))
    sample["point_layer"] = layer_id_from_z(sample["points"][:, 2], float(layer_height))
    return sample
