"""Deterministic scene, defect, noise-zone, and analytic-reference generation."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .errors import (
    E_INPUT_MISSING,
    E_SCHEMA_INCOMPATIBLE,
    E_SCENE_HASH_MISMATCH,
    BusinessError,
)
from .geometry import (
    CameraView,
    build_mesh,
    interpolate_vertex_normals,
    intersect_heightfield,
    normal_difference_magnitude,
    orthonormal_direction_frames,
    percentile_summary,
    reflect,
    scene_camera_views,
)
from .lights import LightSet, generate_light_set, projected_light_terms
from .optics import (
    DirectionConfig,
    PixelOptics,
    analytic_reference,
    prepare_pixel_optics,
    rectangle_probability,
)


MESH_BOUNDS = (-1.0, 1.0)


@dataclass
class Scene:
    arrays: dict[str, np.ndarray]
    views: list[CameraView]
    lights: LightSet
    seed: int
    metadata: dict[str, Any]
    geometry_hash: str
    scene_hash: str
    sampling_config: dict[str, Any]
    direction_config: DirectionConfig

    def view(self, index: int) -> CameraView:
        if index < 0 or index >= len(self.views):
            raise BusinessError(
                E_SCHEMA_INCOMPATIBLE,
                f"view index {index} outside 0..{len(self.views) - 1}",
                {"view_index": index, "view_count": len(self.views)},
            )
        return self.views[index]


DEFAULT_SAMPLING_CONFIG: dict[str, Any] = {
    "initial_samples": 128,
    "noise_zone_samples": 24,
    "resample_samples": 2048,
    "variance_threshold": 0.006,
    "standard_error_threshold": 0.024,
    "tolerance": 0.035,
    "importance_alpha": 0.30,
    "importance_sigma_scale": 0.68,
    "min_region_pixels": 3,
    "aberration_signal_threshold": 0.035,
}


def _hash_parts(parts: dict[str, Any], arrays: list[np.ndarray]) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        contiguous = np.ascontiguousarray(array)
        digest.update(str(contiguous.shape).encode("utf-8"))
        digest.update(str(contiguous.dtype).encode("utf-8"))
        digest.update(contiguous.tobytes())
    digest.update(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return digest.hexdigest()


def compute_geometry_hash(scene_arrays: dict[str, np.ndarray], metadata: dict[str, Any]) -> str:
    keys = (
        "mesh_vertices",
        "mesh_triangles",
        "mesh_normals",
        "mesh_normals_base",
        "pixel_points",
        "pixel_normals",
        "pixel_normals_base",
        "pixel_valid",
    )
    relevant = {
        "seed": metadata.get("seed"),
        "bounds": metadata.get("mirror_bounds"),
        "mesh_grid_n": metadata.get("mesh_grid_n"),
        "views": metadata.get("views"),
        "direction_config": metadata.get("direction_config"),
    }
    return _hash_parts(relevant, [scene_arrays[key] for key in keys])


def compute_scene_hash(geometry_hash: str, lights: LightSet) -> str:
    digest = hashlib.sha256()
    digest.update(geometry_hash.encode("ascii"))
    digest.update(lights.hash_bytes())
    return digest.hexdigest()


def _optics_for(
    arrays: dict[str, np.ndarray],
    view_index: int,
    lights: LightSet,
    direction_config: DirectionConfig,
    normals_key: str = "pixel_normals",
    normal_diff_key: str = "normal_diff_magnitude",
) -> PixelOptics:
    return prepare_pixel_optics(
        arrays["pixel_points"][view_index],
        arrays[normals_key][view_index],
        arrays["pixel_valid"][view_index],
        arrays["camera_rays"][view_index],
        arrays[normal_diff_key][view_index],
        lights,
        direction_config,
    )


def _reference_for_optics(optics: PixelOptics, lights: LightSet) -> np.ndarray:
    return analytic_reference(optics, lights)


def _candidate_index(points: np.ndarray, valid: np.ndarray, x: float, y: float) -> int:
    distance = (points[..., 0] - x) ** 2 + (points[..., 1] - y) ** 2
    distance = np.where(valid, distance, np.inf)
    return int(np.argmin(distance))


def _truth_for_normal_slopes(
    point: np.ndarray,
    camera_ray: np.ndarray,
    base_normal: np.ndarray,
    sigma: float,
    slopes: np.ndarray,
    lights: LightSet,
) -> np.ndarray:
    ref = np.array([0.0, 1.0, 0.0])
    if abs(float(np.dot(base_normal, ref))) > 0.9:
        ref = np.array([1.0, 0.0, 0.0])
    t1 = np.cross(ref, base_normal)
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(base_normal, t1)
    perturbed = base_normal[None, :] + slopes[:, 0:1] * t1[None, :] + slopes[:, 1:2] * t2[None, :]
    perturbed /= np.linalg.norm(perturbed, axis=-1, keepdims=True)
    reflected = reflect(np.broadcast_to(camera_ray, perturbed.shape), perturbed)
    e1, e2 = orthonormal_direction_frames(reflected)
    n = perturbed.shape[0]
    p = np.broadcast_to(point, (n, 1, 3)).copy()
    r = reflected[:, None, :]
    ee1 = e1[:, None, :]
    ee2 = e2[:, None, :]
    terms = projected_light_terms(p, r, ee1, ee2, lights)
    sig = np.full((n, 1), sigma, dtype=np.float64)
    probability = rectangle_probability(
        terms["cx"], terms["cy"], terms["hx"], terms["hy"], sig, terms["front"]
    )
    return np.sum(probability * lights.intensity[None, None, :], axis=-1)[:, 0], perturbed


def select_aberration_spots(
    optics: PixelOptics,
    base_reference: np.ndarray,
    lights: LightSet,
    count: int = 3,
) -> list[dict[str, Any]]:
    """Select dark regions that can be driven bright by a local normal defect."""

    valid = optics.valid
    candidates: list[tuple[float, float]] = []
    for x in np.linspace(-0.72, 0.72, 9):
        for y in np.linspace(-0.72, 0.72, 9):
            candidates.append((float(x), float(y)))

    magnitudes = np.asarray([0.025, 0.045, 0.065, 0.09, 0.115, 0.14], dtype=np.float64)
    angles = np.linspace(0.0, 2.0 * np.pi, 24, endpoint=False)
    xx, yy = np.meshgrid(magnitudes, angles)
    slopes = np.stack([xx.ravel() * np.cos(yy.ravel()), xx.ravel() * np.sin(yy.ravel())], axis=1)

    scored: list[dict[str, Any]] = []
    seen_pixels: list[int] = []
    for x, y in candidates:
        pixel = _candidate_index(optics.points, valid, x, y)
        if not bool(valid.reshape(-1)[pixel]):
            continue
        if any(abs(pixel - other) < 30 for other in seen_pixels):
            continue
        point = optics.points.reshape(-1, 3)[pixel]
        normal = optics.normals.reshape(-1, 3)[pixel]
        ray = optics.camera_rays.reshape(-1, 3)[pixel]
        sigma = float(optics.sigma.reshape(-1)[pixel])
        truth, perturbed = _truth_for_normal_slopes(point, ray, normal, sigma, slopes, lights)
        best_index = int(np.argmax(truth))
        best_truth = float(truth[best_index])
        base_truth = float(base_reference.reshape(-1)[pixel])
        score = best_truth - 0.35 * base_truth
        if best_truth >= 0.16 and base_truth <= 0.55:
            scored.append(
                {
                    "pixel": pixel,
                    "surface_center": point.astype(float).tolist(),
                    "base_truth": base_truth,
                    "best_truth": best_truth,
                    "delta_normal": (perturbed[best_index] - normal).astype(float).tolist(),
                    "score": score,
                }
            )
            seen_pixels.append(pixel)

    scored.sort(key=lambda item: item["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    for item in scored:
        p = np.asarray(item["surface_center"][:2])
        if all(np.linalg.norm(p - np.asarray(other["surface_center"][:2])) >= 0.48 for other in selected):
            item = dict(item)
            item["sigma_surface"] = 0.075
            selected.append(item)
        if len(selected) >= count:
            break
    return selected


def _apply_normal_defects(
    vertices: np.ndarray,
    base_vertex_normals: np.ndarray,
    defects: list[dict[str, Any]],
) -> np.ndarray:
    normals = base_vertex_normals.copy()
    for defect in defects:
        center = np.asarray(defect["surface_center"], dtype=np.float64)
        delta = np.asarray(defect["delta_normal"], dtype=np.float64)
        sigma = float(defect["sigma_surface"])
        weight = np.exp(-((vertices[:, 0] - center[0]) ** 2 + (vertices[:, 1] - center[1]) ** 2) / (2.0 * sigma**2))
        normals += weight[:, None] * delta[None, :]
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    return normals


def _select_noise_zones(
    reference: np.ndarray,
    valid: np.ndarray,
    aberration_mask: np.ndarray,
    count: int = 2,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    height, width = reference.shape
    zone_h, zone_w = min(10, height), min(14, width)
    candidates: list[tuple[float, tuple[int, int, int, int]]] = []
    protected = aberration_mask.copy()
    for _ in range(2):
        protected[1:, :] |= protected[:-1, :]
        protected[:-1, :] |= protected[1:, :]
        protected[:, 1:] |= protected[:, :-1]
        protected[:, :-1] |= protected[:, 1:]
    for y0 in range(2, height - zone_h - 1, 5):
        for x0 in range(2, width - zone_w - 1, 5):
            block = reference[y0 : y0 + zone_h, x0 : x0 + zone_w]
            vblock = valid[y0 : y0 + zone_h, x0 : x0 + zone_w]
            pblock = protected[y0 : y0 + zone_h, x0 : x0 + zone_w]
            if float(np.mean(vblock)) < 0.85 or bool(np.any(pblock)):
                continue
            values = block[vblock]
            if values.size == 0:
                continue
            mean = float(np.mean(values))
            std = float(np.std(values))
            signal_fraction = float(np.mean((values > 0.025) & (values < 0.85)))
            score = std + 0.25 * signal_fraction - 0.12 * abs(mean - 0.28)
            candidates.append((score, (x0, y0, x0 + zone_w - 1, y0 + zone_h - 1)))
    candidates.sort(reverse=True)
    selected: list[tuple[int, int, int, int]] = []
    zones: list[dict[str, Any]] = []
    for score, bbox in candidates:
        if any(not (bbox[2] < other[0] or bbox[0] > other[2] or bbox[3] < other[1] or bbox[1] > other[3]) for other in selected):
            continue
        selected.append(bbox)
        zones.append(
            {
                "bbox_xy": list(bbox),
                "score": float(score),
                "reason": "constructed low-sample zone without known aberration",
            }
        )
        if len(selected) >= count:
            break
    mask = np.zeros_like(valid, dtype=bool)
    for x0, y0, x1, y1 in selected:
        mask[y0 : y1 + 1, x0 : x1 + 1] = True
    return mask, zones


def generate_scene(
    seed: int = 20261206,
    width: int = 64,
    height: int = 64,
    mesh_grid_n: int = 49,
    defect_count: int = 3,
    sampling_config: dict[str, Any] | None = None,
) -> Scene:
    config = dict(DEFAULT_SAMPLING_CONFIG)
    if sampling_config:
        config.update(sampling_config)
    direction_config = DirectionConfig()

    vertices, triangles, base_vertex_normals = build_mesh(mesh_grid_n, MESH_BOUNDS)
    views = scene_camera_views(width, height)

    points_list: list[np.ndarray] = []
    valid_list: list[np.ndarray] = []
    rays_list: list[np.ndarray] = []
    normals_list: list[np.ndarray] = []
    base_normals_list: list[np.ndarray] = []
    normal_diff_list: list[np.ndarray] = []
    base_normal_diff_list: list[np.ndarray] = []
    for view in views:
        points, valid, rays = intersect_heightfield(view, MESH_BOUNDS)
        normals = interpolate_vertex_normals(points, base_vertex_normals, mesh_grid_n, MESH_BOUNDS)
        base_normals = normals.copy()
        diff = normal_difference_magnitude(normals, valid)
        points_list.append(points)
        valid_list.append(valid)
        rays_list.append(rays)
        normals_list.append(normals)
        base_normals_list.append(base_normals)
        normal_diff_list.append(diff)
        base_normal_diff_list.append(diff.copy())

    lights = generate_light_set(seed)
    arrays: dict[str, np.ndarray] = {
        "mesh_vertices": vertices,
        "mesh_triangles": triangles,
        "mesh_normals": base_vertex_normals.copy(),
        "mesh_normals_base": base_vertex_normals.copy(),
        "pixel_points": np.asarray(points_list),
        "pixel_valid": np.asarray(valid_list),
        "camera_rays": np.asarray(rays_list),
        "pixel_normals": np.asarray(normals_list),
        "pixel_normals_base": np.asarray(base_normals_list),
        "normal_diff_magnitude": np.asarray(normal_diff_list),
        "normal_diff_magnitude_base": np.asarray(base_normal_diff_list),
    }

    primary_index = 0
    primary_optics = _optics_for(arrays, primary_index, lights, direction_config)
    primary_reference = _reference_for_optics(primary_optics, lights)
    defects = select_aberration_spots(primary_optics, primary_reference, lights, defect_count)
    if not defects:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "scene generator could not construct a visible analytic aberration spot",
            {"seed": seed, "defect_count": defect_count},
        )

    defective_vertex_normals = _apply_normal_defects(vertices, base_vertex_normals, defects)
    arrays["mesh_normals"] = defective_vertex_normals
    for view_index, view in enumerate(views):
        points = arrays["pixel_points"][view_index]
        valid = arrays["pixel_valid"][view_index]
        normals = interpolate_vertex_normals(points, defective_vertex_normals, mesh_grid_n, MESH_BOUNDS)
        arrays["pixel_normals"][view_index] = normals
        arrays["normal_diff_magnitude"][view_index] = normal_difference_magnitude(normals, valid)

    reference_list: list[np.ndarray] = []
    reference_base_list: list[np.ndarray] = []
    brightness_list: list[np.ndarray] = []
    known_aberration_list: list[np.ndarray] = []
    known_noise_list: list[np.ndarray] = []
    budget_list: list[np.ndarray] = []
    noise_zone_metadata: list[dict[str, Any]] = []

    for view_index in range(len(views)):
        optics = _optics_for(arrays, view_index, lights, direction_config)
        base_optics = _optics_for(
            arrays,
            view_index,
            lights,
            direction_config,
            normals_key="pixel_normals_base",
            normal_diff_key="normal_diff_magnitude_base",
        )
        reference = _reference_for_optics(optics, lights)
        reference_base = _reference_for_optics(base_optics, lights)
        brightness = np.maximum(reference - reference_base, 0.0)

        aberration_mask = np.zeros_like(reference, dtype=bool)
        for defect in defects:
            center = np.asarray(defect["surface_center"], dtype=np.float64)
            sigma = float(defect["sigma_surface"])
            radius = 4.0 * sigma
            local = (
                ((optics.points[..., 0] - center[0]) ** 2 + (optics.points[..., 1] - center[1]) ** 2)
                <= radius * radius
            )
            local_signal = brightness[local]
            threshold = max(
                float(config["aberration_signal_threshold"]),
                0.18 * float(np.max(local_signal)) if local_signal.size else 0.0,
            )
            aberration_mask |= local & (brightness >= threshold)

        noise_mask, noise_zones = _select_noise_zones(reference, optics.valid, aberration_mask, count=2)
        budget = np.full(reference.shape, int(config["initial_samples"]), dtype=np.int32)
        budget[noise_mask] = int(config["noise_zone_samples"])

        reference_list.append(reference)
        reference_base_list.append(reference_base)
        brightness_list.append(brightness)
        known_aberration_list.append(aberration_mask)
        known_noise_list.append(noise_mask)
        budget_list.append(budget)
        noise_zone_metadata.append({"view_index": view_index, "zones": noise_zones})

    arrays["reference_irradiance"] = np.asarray(reference_list)
    arrays["reference_base_irradiance"] = np.asarray(reference_base_list)
    arrays["aberration_brightness"] = np.asarray(brightness_list)
    arrays["known_aberration_mask"] = np.asarray(known_aberration_list)
    arrays["known_noise_mask"] = np.asarray(known_noise_list)
    arrays["sample_budget_map"] = np.asarray(budget_list)

    metadata: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "seed": int(seed),
        "mirror_bounds": list(MESH_BOUNDS),
        "mesh_grid_n": int(mesh_grid_n),
        "width": int(width),
        "height": int(height),
        "views": [view.as_dict() for view in views],
        "lights": lights.as_dict(),
        "sampling_config": config,
        "direction_config": direction_config.as_dict(),
        "defects": defects,
        "noise_zones": noise_zone_metadata,
        "normal_diff_stats": {
            view.view_id: percentile_summary(
                arrays["normal_diff_magnitude"][view_index], arrays["pixel_valid"][view_index]
            )
            for view_index, view in enumerate(views)
        },
        "analytic_reference": {
            "model": "projected rectangular area-light footprint under a local 2-D Gaussian reflection-direction PDF",
            "formula": "sum_l intensity_l * [Phi((cx+hx)/sigma)-Phi((cx-hx)/sigma)] * [Phi((cy+hy)/sigma)-Phi((cy-hy)/sigma)]",
            "normal_cdf_error_bound": 1.5e-7,
        },
        "sampling_model": "Gaussian reflection-direction samples projected into per-light angular rectangles; importance samples use a base/hit-cluster mixture",
    }
    geometry_hash = compute_geometry_hash(arrays, metadata)
    scene_hash = compute_scene_hash(geometry_hash, lights)
    metadata["geometry_hash"] = geometry_hash
    metadata["scene_hash"] = scene_hash
    arrays["metadata_json"] = np.asarray(json.dumps(metadata, sort_keys=True))
    arrays["geometry_hash"] = np.asarray(geometry_hash)
    arrays["scene_hash"] = np.asarray(scene_hash)

    return Scene(
        arrays=arrays,
        views=views,
        lights=lights,
        seed=int(seed),
        metadata=metadata,
        geometry_hash=geometry_hash,
        scene_hash=scene_hash,
        sampling_config=config,
        direction_config=direction_config,
    )


def save_scene(scene: Scene, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **scene.arrays)
    path.with_suffix(".json").write_text(
        json.dumps(scene.metadata, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8"
    )
    return path


REQUIRED_SCENE_KEYS = {
    "mesh_vertices",
    "mesh_triangles",
    "mesh_normals",
    "mesh_normals_base",
    "pixel_points",
    "pixel_valid",
    "camera_rays",
    "pixel_normals",
    "pixel_normals_base",
    "normal_diff_magnitude",
    "normal_diff_magnitude_base",
    "reference_irradiance",
    "reference_base_irradiance",
    "aberration_brightness",
    "known_aberration_mask",
    "known_noise_mask",
    "sample_budget_map",
    "metadata_json",
}


def load_scene(path: str | Path) -> Scene:
    path = Path(path)
    if not path.exists():
        raise BusinessError(E_INPUT_MISSING, f"scene file not found: {path}", {"path": str(path)})
    try:
        with np.load(path, allow_pickle=False) as loaded:
            arrays = {key: loaded[key] for key in loaded.files}
    except Exception as exc:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            f"scene file cannot be read: {path}",
            {"path": str(path), "reason": str(exc)},
        ) from exc
    missing = sorted(REQUIRED_SCENE_KEYS - set(arrays))
    if missing:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "scene file is missing required arrays",
            {"path": str(path), "missing_keys": missing},
        )
    try:
        metadata = json.loads(str(arrays["metadata_json"].item()))
    except Exception as exc:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "scene metadata is not valid JSON",
            {"path": str(path), "reason": str(exc)},
        ) from exc
    if metadata.get("schema_version") != SCHEMA_VERSION:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "scene schema version is incompatible",
            {"expected": SCHEMA_VERSION, "actual": metadata.get("schema_version")},
        )
    views = [
        CameraView(
            view_id=item["view_id"],
            position=tuple(item["position"]),
            target=tuple(item["target"]),
            up=tuple(item["up"]),
            tan_half_angle=float(item["tan_half_angle"]),
            width=int(item["width"]),
            height=int(item["height"]),
        )
        for item in metadata["views"]
    ]
    lights = LightSet.from_dict(metadata["lights"])
    geometry_hash = compute_geometry_hash(arrays, metadata)
    if geometry_hash != metadata.get("geometry_hash"):
        raise BusinessError(
            E_SCENE_HASH_MISMATCH,
            "scene geometry hash does not match persisted metadata",
            {"expected": metadata.get("geometry_hash"), "actual": geometry_hash},
        )
    scene_hash = compute_scene_hash(geometry_hash, lights)
    if scene_hash != metadata.get("scene_hash"):
        raise BusinessError(
            E_SCENE_HASH_MISMATCH,
            "scene hash does not match persisted metadata",
            {"expected": metadata.get("scene_hash"), "actual": scene_hash},
        )
    direction_data = metadata.get("direction_config", {})
    direction_config = DirectionConfig(
        base_sigma=float(direction_data.get("base_sigma", 0.010)),
        normal_gain=float(direction_data.get("normal_gain", 0.95)),
        min_sigma=float(direction_data.get("min_sigma", 0.014)),
        max_sigma=float(direction_data.get("max_sigma", 0.052)),
    )
    expected_shape = (len(views), views[0].height, views[0].width)
    for key in ("pixel_points", "pixel_valid", "reference_irradiance", "sample_budget_map"):
        if arrays[key].shape[:3] != expected_shape:
            raise BusinessError(
                E_SCHEMA_INCOMPATIBLE,
                "scene array shape is incompatible with camera views",
                {"key": key, "shape": list(arrays[key].shape), "expected_prefix": list(expected_shape)},
            )
    return Scene(
        arrays=arrays,
        views=views,
        lights=lights,
        seed=int(metadata["seed"]),
        metadata=metadata,
        geometry_hash=geometry_hash,
        scene_hash=scene_hash,
        sampling_config=dict(metadata["sampling_config"]),
        direction_config=direction_config,
    )


def replace_scene_lights(scene: Scene, lights: LightSet) -> Scene:
    """Create an in-memory scene with changed lights and refreshed references."""

    arrays = {key: value.copy() for key, value in scene.arrays.items() if key != "metadata_json"}
    metadata = json.loads(json.dumps(scene.metadata))
    metadata["lights"] = lights.as_dict()
    reference_list = []
    reference_base_list = []
    brightness_list = []
    known_aberration_list = []
    for view_index in range(len(scene.views)):
        optics = _optics_for(arrays, view_index, lights, scene.direction_config)
        base_optics = _optics_for(
            arrays,
            view_index,
            lights,
            scene.direction_config,
            normals_key="pixel_normals_base",
            normal_diff_key="normal_diff_magnitude_base",
        )
        reference = _reference_for_optics(optics, lights)
        reference_base = _reference_for_optics(base_optics, lights)
        brightness = np.maximum(reference - reference_base, 0.0)
        mask = np.zeros_like(reference, dtype=bool)
        for defect in metadata.get("defects", []):
            center = np.asarray(defect["surface_center"], dtype=np.float64)
            sigma = float(defect["sigma_surface"])
            local = (
                ((optics.points[..., 0] - center[0]) ** 2 + (optics.points[..., 1] - center[1]) ** 2)
                <= (4.0 * sigma) ** 2
            )
            threshold = max(
                float(scene.sampling_config["aberration_signal_threshold"]),
                0.18 * float(np.max(brightness[local])) if bool(np.any(local)) else 0.0,
            )
            mask |= local & (brightness >= threshold)
        reference_list.append(reference)
        reference_base_list.append(reference_base)
        brightness_list.append(brightness)
        known_aberration_list.append(mask)
    arrays["reference_irradiance"] = np.asarray(reference_list)
    arrays["reference_base_irradiance"] = np.asarray(reference_base_list)
    arrays["aberration_brightness"] = np.asarray(brightness_list)
    arrays["known_aberration_mask"] = np.asarray(known_aberration_list)
    geometry_hash = scene.geometry_hash
    scene_hash = compute_scene_hash(geometry_hash, lights)
    metadata["geometry_hash"] = geometry_hash
    metadata["scene_hash"] = scene_hash
    arrays["metadata_json"] = np.asarray(json.dumps(metadata, sort_keys=True))
    arrays["geometry_hash"] = np.asarray(geometry_hash)
    arrays["scene_hash"] = np.asarray(scene_hash)
    return Scene(
        arrays=arrays,
        views=scene.views,
        lights=lights,
        seed=scene.seed,
        metadata=metadata,
        geometry_hash=geometry_hash,
        scene_hash=scene_hash,
        sampling_config=scene.sampling_config,
        direction_config=scene.direction_config,
    )
