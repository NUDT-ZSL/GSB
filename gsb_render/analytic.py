from __future__ import annotations

from typing import Any

import numpy as np

from .bsdf import MaterialTable, fresnel_dielectric
from .geometry import camera_rays, intersect_scene, normalize, refract_direction


def sphere_irradiance(
    point: np.ndarray, normal: np.ndarray, light: dict[str, Any]
) -> np.ndarray:
    point = np.asarray(point, dtype=float)
    normal = normalize(np.asarray(normal, dtype=float))
    center = np.asarray(light["position"], dtype=float)
    radius = float(light["radius"])
    radiance = np.asarray(light.get("radiance", [1.0, 1.0, 1.0]), dtype=float)
    to_light = center[None, :] - point
    distance = np.linalg.norm(to_light, axis=-1)
    direction = to_light / np.maximum(distance[..., None], 1e-12)
    cos_receiver = np.maximum(np.sum(normal * direction, axis=-1), 0.0)
    denominator_sq = np.maximum(distance * distance, radius * radius)
    return np.pi * radiance * (radius * radius) / denominator_sq[..., None] * cos_receiver[..., None]


def rectangle_irradiance_quadrature(
    point: np.ndarray,
    normal: np.ndarray,
    light: dict[str, Any],
    strata: int = 8,
) -> np.ndarray:
    point = np.asarray(point, dtype=float)
    normal = normalize(np.asarray(normal, dtype=float))
    center = np.asarray(light["position"], dtype=float)
    half_u = np.asarray(light["half_u"], dtype=float)
    half_v = np.asarray(light["half_v"], dtype=float)
    radiance = np.asarray(light.get("radiance", [1.0, 1.0, 1.0]), dtype=float)
    light_normal = normalize(np.cross(half_u, half_v))
    rows = len(point)
    grid = (np.arange(strata) + 0.5) / strata
    aa, bb = np.meshgrid(2.0 * grid - 1.0, 2.0 * grid - 1.0, indexing="ij")
    aa = aa.reshape(-1)
    bb = bb.reshape(-1)
    cell_area = 4.0 * np.linalg.norm(half_u) * np.linalg.norm(half_v) / (strata * strata)
    energy = np.zeros((rows, 3), dtype=float)
    for a, b in zip(aa, bb):
        sample = center[None, :] + float(a) * half_u[None, :] + float(b) * half_v[None, :]
        to_light = sample - point
        distance_sq = np.sum(to_light * to_light, axis=1)
        distance = np.sqrt(np.maximum(distance_sq, 1e-12))
        wi = to_light / distance[:, None]
        cos_receiver = np.maximum(np.sum(normal * wi, axis=1), 0.0)
        cos_emitter = np.maximum(-np.sum(light_normal[None, :] * wi, axis=1), 0.0)
        kernel = cos_receiver * cos_emitter / np.maximum(distance_sq, 1e-12) * cell_area
        energy += radiance[None, :] * kernel[:, None]
    return energy


def direct_irradiance(
    scene: Any,
    point: np.ndarray,
    normal: np.ndarray,
    *,
    area_strata: int = 8,
) -> np.ndarray:
    point = np.asarray(point, dtype=float)
    if point.ndim == 1:
        point = point[None, :]
        normal = normal[None, :]
    total = np.zeros((len(point), 3), dtype=float)
    for light in scene.lights:
        if light["type"] == "sphere":
            total += sphere_irradiance(point, normal, light)
        else:
            total += rectangle_irradiance_quadrature(point, normal, light, strata=area_strata)
    return total


def project_point(camera: dict[str, Any], point: np.ndarray, width: int, height: int) -> tuple[float, float, bool]:
    position = np.asarray(camera["position"], dtype=float)
    target = np.asarray(camera["target"], dtype=float)
    forward = normalize(target - position)
    world_up = np.array([0.0, 0.0, 1.0])
    right = normalize(np.cross(forward, world_up))
    camera_up = normalize(np.cross(right, forward))
    fov = float(camera.get("fov_deg", 50.0))
    tan_v = np.tan(np.radians(fov) / 2.0)
    tan_h = tan_v * width / height
    relative = np.asarray(point, dtype=float) - position
    depth = float(np.dot(relative, forward))
    if depth <= 1e-6:
        return -1.0, -1.0, False
    x_cam = float(np.dot(relative, right)) / depth / tan_h
    y_cam = float(np.dot(relative, camera_up)) / depth / tan_v
    u = (x_cam + 1.0) * 0.5 * (width - 1)
    v = (1.0 - y_cam) * 0.5 * (height - 1)
    inside = -1.05 <= x_cam <= 1.05 and -1.05 <= y_cam <= 1.05
    return float(u), float(v), bool(inside)


def analytic_anchor_table(scene: Any, config: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    width = int(config["width"])
    height = int(config["height"])
    for view_index, camera in enumerate(scene.cameras):
        cid = str(camera.get("id", f"cam_{view_index:02d}"))
        anchors = camera.get("reference_anchors", []) or scene.data.get("reference_anchors", [])
        camera_anchors = [a for a in anchors if a.get("camera_id") == cid]
        if not camera_anchors:
            center_ray_o, center_ray_d, _ = camera_rays(camera, width, height)
            center_index = (height // 2) * width + width // 2
            primary = intersect_scene(scene, center_ray_o[center_index:center_index + 1], center_ray_d[center_index:center_index + 1])
            p = primary["point"][0]
            n = primary["normal"][0]
            for light in scene.lights:
                if light["type"] != "sphere":
                    continue
                e = sphere_irradiance(p[None, :], n[None, :], light)[0]
                u, v, inside = project_point(camera, p, width, height)
                rows.append({
                    "view_index": view_index,
                    "camera_id": cid,
                    "anchor_id": f"{cid}_primary_{light['id']}",
                    "reference_kind": "sphere_direct",
                    "light_id": light["id"],
                    "point": [float(x) for x in p],
                    "normal": [float(x) for x in n],
                    "irradiance_rgb": [float(x) for x in e],
                    "irradiance_luminance": float(np.dot(e, [0.2126, 0.7152, 0.0722])),
                    "pixel_u": u,
                    "pixel_v": v,
                    "inside_frame": inside,
                })
            continue

        for anchor_index, anchor in enumerate(camera_anchors):
            kind = anchor.get("kind", "sphere_direct")
            light = scene.light_by_id(str(anchor["light_id"]))
            if light is None:
                continue
            point = np.asarray(anchor["point"], dtype=float)
            normal = np.asarray(anchor.get("normal", [0.0, 0.0, 1.0]), dtype=float)
            if kind == "plane_mirror_reflection":
                mirror_z = float(anchor.get("mirror_plane_z", 0.02))
                source = np.asarray(light["position"], dtype=float).copy()
                source[2] = 2.0 * mirror_z - source[2]
                virtual_light = dict(light)
                virtual_light["position"] = source.tolist()
                irradiance = sphere_irradiance(point[None, :], normal[None, :], virtual_light)[0]
                reference_source = light["id"] + "@plane_mirror_virtual"
            else:
                irradiance = sphere_irradiance(point[None, :], normal[None, :], light)[0]
                reference_source = light["id"]
            material_name = anchor.get("material")
            albedo = np.asarray(scene.materials.get(material_name, {}).get("albedo", [1.0, 1.0, 1.0]), dtype=float) if material_name else np.ones(3)
            expected_radiance = albedo / np.pi * irradiance
            u, v, inside = project_point(camera, point, width, height)
            rows.append({
                "view_index": view_index,
                "camera_id": cid,
                "anchor_id": str(anchor.get("id", f"{cid}_anchor_{anchor_index}")),
                "reference_kind": kind,
                "light_id": reference_source,
                "original_light_id": light["id"],
                "material": material_name,
                "point": [float(x) for x in point],
                "normal": [float(x) for x in normal],
                "irradiance_rgb": [float(x) for x in irradiance],
                "irradiance_luminance": float(np.dot(irradiance, [0.2126, 0.7152, 0.0722])),
                "expected_radiance_rgb": [float(x) for x in expected_radiance],
                "expected_radiance_luminance": float(np.dot(expected_radiance, [0.2126, 0.7152, 0.0722])),
                "pixel_u": u,
                "pixel_v": v,
                "inside_frame": bool(inside),
            })
    return rows


def analytic_view_map(
    scene: Any,
    camera: dict[str, Any],
    config: dict[str, Any],
    *,
    max_depth: int | None = None,
) -> dict[str, np.ndarray]:
    width = int(camera.get("width", config["width"]))
    height = int(camera.get("height", config["height"]))
    depth_limit = int(config["max_depth"] if max_depth is None else max_depth)
    origins, directions, _ = camera_rays(camera, width, height)
    materials = MaterialTable.from_scene(scene)
    background = np.asarray(scene.data.get("background_radiance", [0.0, 0.0, 0.0]), dtype=float)

    def evaluate(o: np.ndarray, d: np.ndarray, remaining: int) -> np.ndarray:
        result = intersect_scene(scene, o, d)
        output = np.zeros((len(o), 3), dtype=float)
        hit = result["hit"]
        if np.any(~hit):
            output[~hit] = background[None, :]
        emitter = hit & (result["material"] == -1)
        if np.any(emitter):
            output[emitter] = result["emission"][emitter]

        diffuse = hit & (result["material"] >= 0) & (materials.type_code[np.clip(result["material"], 0, len(materials.names) - 1)] == 0)
        if np.any(diffuse):
            p = result["point"][diffuse]
            n = result["normal"][diffuse]
            e = direct_irradiance(scene, p, n, area_strata=6)
            mat_idx = result["material"][diffuse]
            albedo = materials.albedo[np.clip(mat_idx, 0, len(materials.names) - 1)]
            output[diffuse] += albedo / np.pi * e

        dielectric = hit & (result["material"] >= 0) & (materials.type_code[np.clip(result["material"], 0, len(materials.names) - 1)] == 1)
        if np.any(dielectric) and remaining > 0:
            idx = np.nonzero(dielectric)[0]
            p = result["point"][idx]
            n = result["normal"][idx]
            ray_d = d[idx]
            mat_idx = result["material"][idx]
            params = materials.gather(mat_idx)
            cos_i = np.clip(-np.sum(ray_d * n, axis=1), 0.0, 1.0)
            fresnel = fresnel_dielectric(cos_i, params["ior"])
            reflect_dir = normalize(ray_d - 2.0 * np.sum(ray_d * n, axis=1, keepdims=True) * n)
            reflect_child = evaluate(p + reflect_dir * 1.0e-4, reflect_dir, remaining - 1)
            output[idx] += fresnel[:, None] * params["color"] * reflect_child

            eta = 1.0 / np.maximum(params["ior"], 1.0001)
            k = 1.0 - eta * eta * (1.0 - cos_i * cos_i)
            valid_refract = k >= 0.0
            if np.any(valid_refract):
                refract_dir = refract_direction(ray_d[valid_refract], n[valid_refract], eta[valid_refract])
                if refract_dir is not None:
                    child = evaluate(
                        p[valid_refract] + refract_dir * 1.0e-4,
                        refract_dir,
                        remaining - 1,
                    )
                    weights = (
                        (1.0 - fresnel[valid_refract])[:, None]
                        * params["transmission"][valid_refract, None]
                        * params["color"][valid_refract]
                    )
                    output[idx[valid_refract]] += weights * child
        return output

    radiance = evaluate(origins, directions, depth_limit)
    return {"rgb": radiance.reshape(height, width, 3), "origins": origins, "directions": directions}
