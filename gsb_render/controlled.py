from __future__ import annotations

from typing import Any

import numpy as np

from .geometry import camera_rays, intersect_scene
from .scene import Scene
from .tracer import PathTracer, luminance

CONTROLLED_SEED = 20261207


def _base_scene(title: str, materials: dict[str, Any], lights: list[dict[str, Any]], primitives: list[dict[str, Any]], camera: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "gsb-controlled-scene/1.0",
        "seed": CONTROLLED_SEED,
        "title": title,
        "coordinate_system": {"up": "z", "unit": "meter"},
        "background_radiance": [0.0, 0.0, 0.0],
        "materials": materials,
        "lights": lights,
        "primitives": primitives,
        "cameras": [camera],
        "reference_anchors": [],
        "caustic_families": [],
    }


def mirror_only_scene() -> dict[str, Any]:
    scene = _base_scene(
        "对照场景A：仅镜面反射",
        {
            "mirror": {"type": "dielectric", "ior": 100.0, "roughness": 0.002, "transmission": 0.0, "base_color": [1.0, 1.0, 1.0]},
        },
        [{
            "id": "small_mirror_sphere", "type": "sphere",
            "position": [0.58, -1.18, 1.48], "radius": 0.035,
            "radiance": [1.0, 0.72, 0.42], "power_weight": 1.0,
        }],
        [{
            "id": "mirror_plane", "kind": "quad", "material": "mirror",
            "vertices": [[-1.25, 0.0, 0.15], [1.25, 0.0, 0.15], [1.25, 0.0, 2.25], [-1.25, 0.0, 2.25]],
            "metadata": {"case": "mirror_only"},
        }],
        {"id": "controlled_mirror_cam", "position": [0.0, -2.65, 1.28], "target": [0.0, 0.0, 1.18], "fov_deg": 46.0, "width": 32, "height": 24},
    )
    scene["roi_primitive_id"] = "mirror_plane"
    return scene


def diffuse_only_scene() -> dict[str, Any]:
    scene = _base_scene(
        "对照场景B：仅漫反射",
        {
            "diffuse_wall": {"type": "diffuse", "albedo": [0.72, 0.68, 0.60], "roughness": 0.9},
            "diffuse_floor": {"type": "diffuse", "albedo": [0.35, 0.34, 0.32], "roughness": 0.8},
        },
        [
            {"id": "broad_area", "type": "area", "position": [-0.4, -0.8, 2.6], "half_u": [0.9, 0, 0], "half_v": [0, 0, 0.35], "radiance": [1.0, 0.92, 0.82], "power_weight": 5.0},
            {"id": "soft_sphere", "type": "sphere", "position": [0.8, -1.2, 1.7], "radius": 0.16, "radiance": [0.8, 0.88, 1.0], "power_weight": 2.0},
        ],
        [
            {"id": "diffuse_wall", "kind": "quad", "material": "diffuse_wall", "vertices": [[-1.6, 0.0, 0.0], [1.6, 0.0, 0.0], [1.6, 0.0, 2.4], [-1.6, 0.0, 2.4]]},
            {"id": "diffuse_floor", "kind": "quad", "material": "diffuse_floor", "vertices": [[-2.0, -3.0, 0.0], [2.0, -3.0, 0.0], [2.0, 1.0, 0.0], [-2.0, 1.0, 0.0]]},
        ],
        {"id": "controlled_diffuse_cam", "position": [0.0, -2.4, 1.25], "target": [0.0, 0.0, 1.05], "fov_deg": 52.0, "width": 32, "height": 24},
    )
    scene["roi_primitive_id"] = "diffuse_wall"
    return scene


def small_caustic_scene() -> dict[str, Any]:
    from .caustics import run_caustic_verification

    glass_triangles = []
    nx, nz = 10, 8
    width, height = 1.1, 1.5
    cx, cy, cz = 0.0, 0.0, 1.05
    us = np.linspace(-width / 2, width / 2, nx + 1)
    zs = np.linspace(cz - height / 2, cz + height / 2, nz + 1)
    grid = np.zeros((nz + 1, nx + 1, 3))
    for j, z in enumerate(zs):
        for i, u in enumerate(us):
            y = cy + 0.07 * (1.0 - (u / (width / 2)) ** 2)
            grid[j, i] = [cx + u, y, z]
    for j in range(nz):
        for i in range(nx):
            p00, p10 = grid[j, i], grid[j, i + 1]
            p01, p11 = grid[j + 1, i], grid[j + 1, i + 1]
            glass_triangles.extend([np.stack([p00, p10, p11]).tolist(), np.stack([p00, p11, p01]).tolist()])
    scene = _base_scene(
        "对照场景C：小立体角光源焦散",
        {
            "curved_glass": {"type": "dielectric", "ior": 1.52, "roughness": 0.01, "transmission": 0.97, "base_color": [0.9, 0.97, 1.0]},
            "caustic_receiver": {"type": "diffuse", "albedo": [0.88, 0.86, 0.78], "roughness": 0.95},
        },
        [{
            "id": "tiny_caustic_sphere", "type": "sphere",
            "position": [0.42, -0.55, 1.22], "radius": 0.035,
            "radiance": [1.0, 0.55, 0.22], "power_weight": 1.0,
        }],
        [
            {"id": "curved_glass_lens", "kind": "triangle_mesh", "material": "curved_glass", "triangles": glass_triangles},
            {"id": "caustic_receiver_plane", "kind": "quad", "material": "caustic_receiver", "vertices": [[-0.62, 0.82, 0.42], [0.62, 0.82, 0.42], [0.62, 0.82, 1.72], [-0.62, 0.82, 1.72]]},
        ],
        {"id": "controlled_caustic_cam", "position": [0.0, -2.2, 1.25], "target": [0.0, 0.25, 1.05], "fov_deg": 50.0, "width": 32, "height": 24},
    )
    scene["caustic_families"] = [{
        "id": "controlled_glass_caustic",
        "kind": "triangle_refraction",
        "light_id": "tiny_caustic_sphere",
        "optical_primitive_id": "curved_glass_lens",
        "receiver_primitive_id": "caustic_receiver_plane",
        "receiver_axis": "y",
        "receiver_value": 0.82,
        "receiver_bounds": [-0.60, 0.45, 0.60, 1.70],
        "grid": [120, 100],
        "blur_sigma_m": 0.022,
        "detection_sigma_m": 0.04,
        "region_relative_threshold": 0.18,
        "dilate_iterations": 2,
    }]
    scene["roi_primitive_id"] = "curved_glass_lens"
    return scene


def run_strategy_variance(scene_dict: dict[str, Any], config: dict[str, Any], samples: int = 48) -> dict[str, Any]:
    scene = Scene.from_dict(scene_dict)
    camera = scene.cameras[0]
    cfg = dict(config)
    cfg["width"] = int(camera.get("width", 32))
    cfg["height"] = int(camera.get("height", 24))
    cfg["max_depth"] = min(int(cfg.get("max_depth", 3)), 4)
    cam_origins, cam_directions, _ = camera_rays(camera, cfg["width"], cfg["height"])
    primary = intersect_scene(scene, cam_origins, cam_directions)
    surface_ids = np.array(
        [scene.surface_registry[index]["id"] if index >= 0 else "" for index in primary["surface"]],
        dtype=str,
    )
    roi_flat = surface_ids == scene_dict.get("roi_primitive_id", "")
    if not np.any(roi_flat):
        roi_flat = np.ones(cfg["width"] * cfg["height"], dtype=bool)
    roi_mask = roi_flat.reshape(cfg["height"], cfg["width"])

    def variance_row(strategy: str, sample_count: int, mean_rgb: np.ndarray, path_luminance: np.ndarray, variance: np.ndarray) -> dict[str, Any]:
        luminance_map = luminance(mean_rgb)
        return {
            "scene": scene_dict["title"],
            "case_id": scene_dict.get("schema_version", ""),
            "strategy": strategy,
            "samples_per_pixel": sample_count,
            "roi_primitive_id": scene_dict.get("roi_primitive_id", ""),
            "roi_pixel_count": int(np.sum(roi_mask)),
            "mean_variance": float(np.mean(variance)),
            "median_variance": float(np.median(variance)),
            "p95_variance": float(np.percentile(variance, 95)),
            "peak_variance": float(np.max(variance)),
            "roi_mean_variance": float(np.mean(variance[roi_mask])),
            "roi_p95_variance": float(np.percentile(variance[roi_mask], 95)),
            "mean_luminance": float(np.mean(luminance_map)),
            "roi_mean_luminance": float(np.mean(luminance_map[roi_mask])),
            "nonzero_pixel_fraction": float(np.mean(luminance_map > 1e-6)),
        }

    rows = []
    maps: dict[str, np.ndarray] = {}
    single_results: dict[str, dict[str, Any]] = {}
    for strategy in ("bsdf", "light", "cosine"):
        tracer = PathTracer(scene)
        result = tracer.trace_view(camera, cfg, CONTROLLED_SEED + len(strategy) * 101, samples=samples, mode="single", force_strategy=strategy)
        single_results[strategy] = result
        variance = np.var(result["path_luminance"], axis=2, ddof=1)
        rows.append(variance_row(f"single_{strategy}", samples, result["mean_rgb"], result["path_luminance"], variance))
        maps[strategy] = result["mean_rgb"]

    mis_tracer = PathTracer(scene)
    mis_result = mis_tracer.trace_view(camera, cfg, CONTROLLED_SEED + 777, samples=samples, mode="mixed")
    mis_variance = np.var(mis_result["path_luminance"], axis=2, ddof=1)
    rows.append(variance_row("mis_balance_mixture", samples, mis_result["mean_rgb"], mis_result["path_luminance"], mis_variance))
    maps["mis"] = mis_result["mean_rgb"]

    fused_luminance = np.zeros_like(single_results["bsdf"]["path_luminance"])
    fused_rgb = np.zeros_like(single_results["bsdf"]["samples_rgb"])
    weight_sum = np.zeros_like(fused_luminance)
    for strategy_code, strategy in enumerate(("bsdf", "light", "cosine")):
        result = single_results[strategy]
        pdf_table = result["first_pdfs"]
        denominator = np.sum(pdf_table, axis=-1)
        balance_weight = np.where(
            np.isfinite(denominator) & (denominator > 1e-12),
            pdf_table[..., strategy_code] / np.maximum(denominator, 1e-12),
            0.0,
        )
        fused_luminance += balance_weight * result["path_luminance"]
        fused_rgb += balance_weight[..., None] * result["samples_rgb"]
        weight_sum += balance_weight
    terminal_mask = weight_sum <= 1e-12
    fused_luminance[terminal_mask] = single_results["bsdf"]["path_luminance"][terminal_mask]
    fused_rgb[terminal_mask] = single_results["bsdf"]["samples_rgb"][terminal_mask]
    fused_variance = np.var(fused_luminance, axis=2, ddof=1)
    fused_mean_rgb = fused_rgb.mean(axis=2)
    fused_row = variance_row(
        "mis_balance_three_candidate", samples, fused_mean_rgb, fused_luminance, fused_variance
    )
    fused_row["mean_balance_weight_sum"] = float(np.mean(weight_sum))
    rows.append(fused_row)
    maps["mis_balance"] = fused_mean_rgb

    variances = {row["strategy"]: row["mean_variance"] for row in rows}
    roi_variances = {row["strategy"]: row["roi_mean_variance"] for row in rows}
    single_values = [roi_variances[f"single_{name}"] for name in ("bsdf", "light", "cosine")]
    global_single_values = [variances[f"single_{name}"] for name in ("bsdf", "light", "cosine")]
    worst_single = max(single_values)
    best_single = min(single_values)
    mis_var = roi_variances["mis_balance_three_candidate"]
    summary = {
        "scene_id": scene_dict["title"],
        "worst_single_strategy": ["bsdf", "light", "cosine"][int(np.argmax(single_values))],
        "best_single_strategy": ["bsdf", "light", "cosine"][int(np.argmin(single_values))],
        "worst_single_variance": worst_single,
        "best_single_variance": best_single,
        "mis_variance": mis_var,
        "global_worst_single_variance": max(global_single_values),
        "global_mis_variance": variances["mis_balance_three_candidate"],
        "mis_mixture_variance": variances["mis_balance_mixture"],
        "reduction_vs_worst_single": float((worst_single - mis_var) / max(worst_single, 1e-12)),
        "reduction_vs_best_single": float((best_single - mis_var) / max(best_single, 1e-12)),
        "reduction_vs_geometric_mean_single": float(
            1.0 - mis_var / max(float(np.exp(np.mean(np.log(np.maximum(single_values, 1e-12))))), 1e-12)
        ),
    }
    caustic_report = None
    if scene_dict.get("caustic_families"):
        caustic_cfg = dict(cfg)
        caustic_cfg["caustic_layers"] = 32768
        caustic_cfg["caustic_reference_layers"] = 65536
        caustic_cfg["caustic_grid"] = [120, 100]
        from .caustics import run_caustic_verification
        caustic_report = run_caustic_verification(scene, caustic_cfg, CONTROLLED_SEED)
    return {"rows": rows, "summary": summary, "maps": maps, "caustic": caustic_report}


def run_all_controlled(config: dict[str, Any], samples: int = 48) -> dict[str, Any]:
    scenes = [mirror_only_scene(), diffuse_only_scene(), small_caustic_scene()]
    all_rows: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    caustic_regions = []
    for scene_dict in scenes:
        experiment = run_strategy_variance(scene_dict, config, samples=samples)
        all_rows.extend(experiment["rows"])
        summaries.append(experiment["summary"])
        if experiment["caustic"] is not None:
            caustic_regions.extend(experiment["caustic"]["regions"])
    return {"rows": all_rows, "summaries": summaries, "caustic_regions": caustic_regions, "scenes": scenes}
