from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np

from .analytic import sphere_irradiance
from .bsdf import fresnel_dielectric
from .geometry import _height_grid_sample, normalize, refract_direction, reflect_direction


def gaussian_kernel1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(np.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return kernel / kernel.sum()


def gaussian_blur2d(field: np.ndarray, sigma: float = 1.5) -> np.ndarray:
    kernel = gaussian_kernel1d(sigma)
    padded = np.pad(field, ((len(kernel) // 2, len(kernel) // 2), (len(kernel) // 2, len(kernel) // 2)), mode="reflect")
    horizontal = np.apply_along_axis(lambda row: np.convolve(row, kernel, mode="valid"), axis=1, arr=padded)
    vertical = np.apply_along_axis(lambda col: np.convolve(col, kernel, mode="valid"), axis=0, arr=horizontal)
    return vertical


def gaussian_blur_physical(
    field: np.ndarray, du: float, dv: float, sigma_m: float
) -> np.ndarray:
    sigma_x = max(0.35, sigma_m / max(du, 1e-9))
    sigma_y = max(0.35, sigma_m / max(dv, 1e-9))
    kernel_x = gaussian_kernel1d(sigma_x)
    kernel_y = gaussian_kernel1d(sigma_y)
    pad_x = len(kernel_x) // 2
    pad_y = len(kernel_y) // 2
    padded_x = np.pad(field, ((0, 0), (pad_x, pad_x)), mode="reflect")
    horizontal = np.apply_along_axis(
        lambda row: np.convolve(row, kernel_x, mode="valid"), axis=1, arr=padded_x
    )
    padded_y = np.pad(horizontal, ((pad_y, pad_y), (0, 0)), mode="reflect")
    vertical = np.apply_along_axis(
        lambda col: np.convolve(col, kernel_y, mode="valid"), axis=0, arr=padded_y
    )
    return vertical


def connected_components(mask: np.ndarray) -> list[dict[str, Any]]:
    height, width = mask.shape
    labels = np.full((height, width), -1, dtype=int)
    components: list[dict[str, Any]] = []
    neighbors = ((1, 0), (-1, 0), (0, 1), (0, -1))
    for start_y in range(height):
        for start_x in range(width):
            if not mask[start_y, start_x] or labels[start_y, start_x] != -1:
                continue
            component_id = len(components)
            queue = deque([(start_y, start_x)])
            labels[start_y, start_x] = component_id
            cells: list[tuple[int, int]] = []
            while queue:
                y, x = queue.popleft()
                cells.append((y, x))
                for dy, dx in neighbors:
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and labels[ny, nx] == -1:
                        labels[ny, nx] = component_id
                        queue.append((ny, nx))
            components.append({"id": component_id, "cells": cells, "labels": labels})
    return components


def dilate_mask(mask: np.ndarray, iterations: int = 2) -> np.ndarray:
    result = mask.copy()
    for _ in range(iterations):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        dilated = result.copy()
        for dy in range(3):
            for dx in range(3):
                if dy == 1 and dx == 1:
                    continue
                dilated |= padded[dy:dy + result.shape[0], dx:dx + result.shape[1]]
        result = dilated
    return result


def _receiver_coordinates(
    family: dict[str, Any], q: np.ndarray, nx: int | None = None, ny: int | None = None
) -> tuple[np.ndarray, np.ndarray, float, float, float, float]:
    axis = family.get("receiver_axis", "y")
    value = float(family["receiver_value"])
    bounds = list(map(float, family["receiver_bounds"]))
    u_min, v_min, u_max, v_max = bounds
    if axis == "y":
        u = q[:, 0]
        v = q[:, 2]
    elif axis == "z":
        u = q[:, 0]
        v = q[:, 1]
    else:
        raise ValueError(f"不支持的接收面轴: {axis}")
    family_grid = family.get("grid", [160, 120])
    nx_value = int(nx if nx is not None else family_grid[0])
    ny_value = int(ny if ny is not None else family_grid[1])
    du = (u_max - u_min) / max(nx_value, 2)
    dv = (v_max - v_min) / max(ny_value, 2)
    return u, v, du, dv, u_min, v_min


def _deposit_receiver(
    family: dict[str, Any],
    q: np.ndarray,
    power: np.ndarray,
    grid_size: list[int],
) -> np.ndarray:
    nx, ny = grid_size
    field = np.zeros((ny, nx), dtype=float)
    if len(q) == 0:
        return field
    u, v, du, dv, u_min, v_min = _receiver_coordinates(family, q, nx, ny)
    fx = (u - u_min) / du
    fy = (v - v_min) / dv
    ix = np.floor(fx).astype(int)
    iy = np.floor(fy).astype(int)
    tx = fx - ix
    ty = fy - iy
    cell_area = du * dv
    for ox, oy, weight_bilinear in (
        (0, 0, (1.0 - tx) * (1.0 - ty)),
        (1, 0, tx * (1.0 - ty)),
        (0, 1, (1.0 - tx) * ty),
        (1, 1, tx * ty),
    ):
        gx = ix + ox
        gy = iy + oy
        valid = (gx >= 0) & (gx < nx) & (gy >= 0) & (gy < ny)
        if not np.any(valid):
            continue
        contributions = power[valid] * weight_bilinear[valid] / cell_area
        np.add.at(field, (gy[valid], gx[valid]), contributions)
    return field


def _sample_water_family(scene: Any, family: dict[str, Any], layers: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    hf = next(item for item in scene.heightfields if item["id"] == family["optical_primitive_id"])
    light = scene.light_by_id(family["light_id"])
    xmin, ymin, xmax, ymax = map(float, hf["bounds"])
    aspect = (xmax - xmin) / max(y_max := ymax - ymin, 1e-9)
    nx_strata = max(4, int(round(np.sqrt(layers * aspect))))
    ny_strata = max(4, int(round(layers / nx_strata)))
    total = nx_strata * ny_strata
    ix = np.arange(nx_strata)[:, None]
    iy = np.arange(ny_strata)[None, :]
    jitter_x = rng.random((nx_strata, ny_strata))
    jitter_y = rng.random((nx_strata, ny_strata))
    sx = (ix + jitter_x) / nx_strata
    sy = (iy + jitter_y) / ny_strata
    x = (xmin + sx * (xmax - xmin)).reshape(-1)
    y = (ymin + sy * (ymax - ymin)).reshape(-1)
    height, grad_x, grad_y = _height_grid_sample(hf, x, y)
    p = np.stack([x, y, height], axis=1)
    normal = normalize(np.stack([-grad_x, -grad_y, np.ones_like(height)], axis=1))
    source = np.asarray(light["position"], dtype=float)
    to_source = source[None, :] - p
    source_distance = np.linalg.norm(to_source, axis=1)
    n_toward_source = normal.copy()
    flip = np.sum(n_toward_source * to_source, axis=1) < 0
    n_toward_source[flip] = -n_toward_source[flip]
    incident = normalize(p - source[None, :])
    outgoing = reflect_direction(incident, normal)
    cos_i = np.clip(np.sum(n_toward_source * normalize(to_source), axis=1), 0.0, 1.0)
    fresnel = fresnel_dielectric(cos_i, float(scene.materials[hf["material"]].get("ior", 1.333)))
    source_e = sphere_irradiance(p, n_toward_source, light)[:, 1]
    sample_area = (xmax - xmin) * (ymax - ymin) / total
    power = source_e * sample_area * fresnel

    axis = family["receiver_axis"]
    value = float(family["receiver_value"])
    if axis == "y":
        denominator = outgoing[:, 1]
        t = np.where(np.abs(denominator) > 1e-8, (value - p[:, 1]) / np.where(np.abs(denominator) > 1e-8, denominator, 1.0), -1.0)
        q = p + outgoing * t[:, None]
        q[:, 1] = value
        valid = (t > 1e-5) & np.isfinite(t) & (np.abs(denominator) > 1e-8)
    else:
        denominator = outgoing[:, 2]
        t = np.where(np.abs(denominator) > 1e-8, (value - p[:, 2]) / np.where(np.abs(denominator) > 1e-8, denominator, 1.0), -1.0)
        q = p + outgoing * t[:, None]
        q[:, 2] = value
        valid = (t > 1e-5) & np.isfinite(t) & (np.abs(denominator) > 1e-8)
    bounds = family["receiver_bounds"]
    if axis == "y":
        valid &= (q[:, 0] >= bounds[0]) & (q[:, 0] <= bounds[2]) & (q[:, 2] >= bounds[1]) & (q[:, 2] <= bounds[3])
    else:
        valid &= (q[:, 0] >= bounds[0]) & (q[:, 0] <= bounds[2]) & (q[:, 1] >= bounds[1]) & (q[:, 1] <= bounds[3])
    return q[valid], power[valid]


def _sample_glass_family(scene: Any, family: dict[str, Any], layers: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    primitive = scene.primitive_by_id(family["optical_primitive_id"])
    if primitive is None or primitive["kind"] != "triangle_mesh":
        raise ValueError(f"玻璃焦散族 {family['id']} 的光学基元不是三角网格")
    triangles = np.asarray(primitive["triangles"], dtype=float).reshape(-1, 3, 3)
    light = scene.light_by_id(family["light_id"])
    material = scene.materials[primitive["material"]]
    ior = float(material.get("ior", 1.52))
    transmission = float(material.get("transmission", 0.96))
    samples_per_triangle = max(1, int(np.ceil(layers / max(len(triangles), 1))))
    strata_side = max(2, int(np.ceil(np.sqrt(samples_per_triangle))))
    source = np.asarray(light["position"], dtype=float)
    q_list: list[np.ndarray] = []
    power_list: list[np.ndarray] = []

    grid_u = (np.arange(strata_side)[:, None] + rng.random((strata_side, strata_side))) / strata_side
    grid_v = (np.arange(strata_side)[None, :] + rng.random((strata_side, strata_side))) / strata_side
    sqrt_u = np.sqrt(grid_u).reshape(-1)
    bary_a = 1.0 - sqrt_u
    bary_b = sqrt_u * (1.0 - grid_v.reshape(-1))
    bary_c = sqrt_u * grid_v.reshape(-1)
    bary = np.stack([bary_a, bary_b, bary_c], axis=1)

    for triangle in triangles:
        v0, v1, v2 = triangle
        area_vector = np.cross(v1 - v0, v2 - v0)
        area = 0.5 * float(np.linalg.norm(area_vector))
        if area <= 1e-12:
            continue
        face_normal = normalize(area_vector)
        p = bary @ triangle
        to_source = source[None, :] - p
        source_distance = np.linalg.norm(to_source, axis=1)
        normal = np.repeat(face_normal[None, :], len(p), axis=0)
        toward = np.sum(normal * to_source, axis=1) < 0
        normal[toward] = -normal[toward]
        incident = normalize(p - source[None, :])
        outgoing = refract_direction(incident, normal, 1.0 / ior)
        if outgoing is None:
            continue
        cos_i = np.clip(np.sum(normal * normalize(to_source), axis=1), 0.0, 1.0)
        fresnel = fresnel_dielectric(cos_i, ior)
        source_e = sphere_irradiance(p, normal, light)[:, 1]
        sample_area = area / len(bary)
        power = source_e * sample_area * (1.0 - fresnel) * transmission
        axis = family["receiver_axis"]
        value = float(family["receiver_value"])
        if axis == "y":
            denominator = outgoing[:, 1]
            t = np.where(np.abs(denominator) > 1e-8, (value - p[:, 1]) / np.where(np.abs(denominator) > 1e-8, denominator, 1.0), -1.0)
            q = p + outgoing * t[:, None]
            q[:, 1] = value
            valid = (t > 1e-5) & (np.abs(denominator) > 1e-8)
            bounds = family["receiver_bounds"]
            valid &= (q[:, 0] >= bounds[0]) & (q[:, 0] <= bounds[2]) & (q[:, 2] >= bounds[1]) & (q[:, 2] <= bounds[3])
        else:
            denominator = outgoing[:, 2]
            t = np.where(np.abs(denominator) > 1e-8, (value - p[:, 2]) / np.where(np.abs(denominator) > 1e-8, denominator, 1.0), -1.0)
            q = p + outgoing * t[:, None]
            q[:, 2] = value
            valid = (t > 1e-5) & (np.abs(denominator) > 1e-8)
            bounds = family["receiver_bounds"]
            valid &= (q[:, 0] >= bounds[0]) & (q[:, 0] <= bounds[2]) & (q[:, 1] >= bounds[1]) & (q[:, 1] <= bounds[3])
        if np.any(valid):
            q_list.append(q[valid])
            power_list.append(power[valid])
    if not q_list:
        return np.zeros((0, 3)), np.zeros(0)
    return np.concatenate(q_list, axis=0), np.concatenate(power_list, axis=0)


def integrate_family(
    scene: Any,
    family: dict[str, Any],
    layers: int,
    seed: int,
    grid_size: list[int] | None = None,
) -> dict[str, Any]:
    grid = grid_size or list(family.get("grid", [160, 120]))
    rng = np.random.default_rng(seed)
    if family["kind"] == "heightfield_reflection":
        q, power = _sample_water_family(scene, family, layers, rng)
    elif family["kind"] == "triangle_refraction":
        q, power = _sample_glass_family(scene, family, layers, rng)
    else:
        raise ValueError(f"未知焦散类型: {family['kind']}")
    field = _deposit_receiver(family, q, power, grid)
    bounds = list(map(float, family["receiver_bounds"]))
    du = (bounds[2] - bounds[0]) / max(grid[0], 2)
    dv = (bounds[3] - bounds[1]) / max(grid[1], 2)
    if "blur_sigma_m" in family:
        smoothed = gaussian_blur_physical(field, du, dv, float(family["blur_sigma_m"]))
    else:
        smoothed = gaussian_blur2d(field, sigma=float(family.get("blur_sigma", 1.2)))
    return {
        "family_id": family["id"],
        "field": field,
        "smoothed": smoothed,
        "hit_count": int(len(q)),
        "total_power": float(np.sum(power)),
        "grid": grid,
        "layers": int(layers),
    }


def detect_regions(
    integration: dict[str, Any],
    family: dict[str, Any],
    threshold_quantile: float,
    reference: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    field = integration["smoothed"]
    nx, ny = integration["grid"]
    bounds = list(map(float, family["receiver_bounds"]))
    u_min, v_min, u_max, v_max = bounds
    du = (u_max - u_min) / max(nx, 2)
    dv = (v_max - v_min) / max(ny, 2)
    if "detection_sigma_m" in family:
        cluster_field = gaussian_blur_physical(field, du, dv, float(family["detection_sigma_m"]))
    else:
        detection_sigma = float(family.get("detection_sigma", 2.2))
        cluster_field = gaussian_blur2d(field, sigma=detection_sigma)
    relative_floor = float(family.get("region_relative_threshold", 0.16))
    threshold = max(
        float(np.quantile(cluster_field, threshold_quantile)),
        float(cluster_field.max()) * relative_floor if cluster_field.size else 0.0,
    )
    mask = cluster_field >= threshold
    mask = dilate_mask(mask, iterations=int(family.get("dilate_iterations", 2)))
    components = connected_components(mask)
    regions: list[dict[str, Any]] = []

    ref_regions = []
    if reference is not None:
        ref_field = reference["smoothed"]
        if "detection_sigma_m" in family:
            ref_cluster = gaussian_blur_physical(ref_field, du, dv, float(family["detection_sigma_m"]))
        else:
            ref_cluster = gaussian_blur2d(ref_field, sigma=detection_sigma)
        ref_threshold = max(
            float(np.quantile(ref_cluster, threshold_quantile)),
            float(ref_cluster.max()) * relative_floor,
        )
        ref_mask = dilate_mask(ref_cluster >= ref_threshold, iterations=int(family.get("dilate_iterations", 2)))
        ref_components = connected_components(ref_mask)
        for component in ref_components:
            cells = np.array(component["cells"])
            if len(cells) < 24:
                continue
            values = ref_field[cells[:, 0], cells[:, 1]]
            peak_index = int(np.argmax(values))
            py, px = cells[peak_index]
            cluster_values = ref_cluster[cells[:, 0], cells[:, 1]]
            weights = np.maximum(cluster_values, 0.0)
            ref_regions.append({
                "peak": float(values[peak_index]),
                "cluster_peak": float(cluster_values[peak_index]),
                "u": float(np.sum((u_min + (cells[:, 1] + 0.5) * du) * weights) / max(weights.sum(), 1e-12)),
                "v": float(np.sum((v_min + (cells[:, 0] + 0.5) * dv) * weights) / max(weights.sum(), 1e-12)),
                "cell_count": len(cells),
            })

    for component in components:
        cells = np.array(component["cells"])
        if len(cells) < 24:
            continue
        cy, cx = cells[:, 0], cells[:, 1]
        values = field[cy, cx]
        cluster_values = cluster_field[cy, cx]
        peak_local = int(np.argmax(values))
        peak_y, peak_x = int(cy[peak_local]), int(cx[peak_local])
        peak = float(field[peak_y, peak_x])
        peak_u = u_min + (peak_x + 0.5) * du
        peak_v = v_min + (peak_y + 0.5) * dv
        weights = np.maximum(cluster_values, 0.0)
        centroid_u = float(np.sum((u_min + (cx + 0.5) * du) * weights) / np.maximum(weights.sum(), 1e-12))
        centroid_v = float(np.sum((v_min + (cy + 0.5) * dv) * weights) / np.maximum(weights.sum(), 1e-12))
        x0 = u_min + cx.min() * du
        x1 = u_min + (cx.max() + 1) * du
        y0 = v_min + cy.min() * dv
        y1 = v_min + (cy.max() + 1) * dv
        cell_area = du * dv
        integrated = float(np.sum(field[cy, cx]) * cell_area)
        matched_ref = None
        best_distance = float("inf")
        for ref_region in ref_regions:
            distance = float(np.hypot(centroid_u - ref_region["u"], centroid_v - ref_region["v"]))
            if distance < best_distance:
                best_distance = distance
                matched_ref = ref_region
        peak_ref_error = None
        reference_peak = None
        match_radius = max(0.22, 8.0 * max(du, dv))
        if matched_ref is not None and best_distance <= match_radius:
            reference_peak = matched_ref["peak"]
            peak_ref_error = abs(peak - reference_peak) / max(abs(reference_peak), 1e-12)
        regions.append({
            "region_id": f"{family['id']}_R{len(regions) + 1:02d}",
            "family_id": family["id"],
            "cell_count": int(len(cells)),
            "threshold": threshold,
            "peak_irradiance": peak,
            "peak_reference_irradiance_dense": reference_peak,
            "peak_relative_error": peak_ref_error,
            "peak_coordinates_receiver": [peak_u, peak_v],
            "centroid_receiver": [centroid_u, centroid_v],
            "bounds_receiver": [x0, y0, x1, y1],
            "area_m2": float(len(cells) * cell_area),
            "integrated_power_proxy": integrated,
            "matched_reference_distance_m": best_distance if matched_ref is not None else None,
            "detection_threshold": threshold,
        })
    regions.sort(key=lambda row: row["peak_irradiance"], reverse=True)
    for index, region in enumerate(regions):
        region["region_id"] = f"{family['id']}_R{index + 1:02d}"
    return regions


def run_caustic_verification(scene: Any, config: dict[str, Any], seed: int) -> dict[str, Any]:
    all_regions: list[dict[str, Any]] = []
    maps: dict[str, dict[str, np.ndarray]] = {}
    family_reports: list[dict[str, Any]] = []
    grid = list(config["caustic_grid"])
    for family_index, family in enumerate(scene.caustic_families):
        family_seed = int(seed) + 17001 * (family_index + 1)
        family_grid = list(family.get("grid", grid))
        default = integrate_family(scene, family, int(config["caustic_layers"]), family_seed, family_grid)
        reference = integrate_family(
            scene, family, int(config["caustic_reference_layers"]), family_seed + 9091, family_grid
        )
        regions = detect_regions(
            default, family, float(config["caustic_threshold_quantile"]), reference=reference
        )
        for region in regions:
            region["seed"] = family_seed
        all_regions.extend(regions)
        maps[family["id"]] = {
            "irradiance": default["smoothed"],
            "raw": default["field"],
            "reference": reference["smoothed"],
        }
        errors = [r["peak_relative_error"] for r in regions if r["peak_relative_error"] is not None]
        family_reports.append({
            "family_id": family["id"],
            "kind": family["kind"],
            "light_id": family["light_id"],
            "optical_primitive_id": family["optical_primitive_id"],
            "receiver_primitive_id": family["receiver_primitive_id"],
            "sampled_hits": default["hit_count"],
            "reference_hits": reference["hit_count"],
            "total_power": default["total_power"],
            "region_count": len(regions),
            "mean_peak_relative_error": float(np.mean(errors)) if errors else None,
            "max_peak_relative_error": float(np.max(errors)) if errors else None,
        })
    return {"regions": all_regions, "maps": maps, "families": family_reports}
