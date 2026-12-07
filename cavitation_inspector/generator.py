"""Deterministic synthetic turbine-surface image and instance-truth generator."""

import math
import os

import numpy as np
from PIL import Image

from .mask_utils import (
    atomic_write_json,
    ensure_dir,
    mask_area_pixels,
    save_mask_png,
)


PART_BASE_DEFECTS = {
    "cluster": {
        "center_mm": [-9.0, -6.0],
        "lobe_offsets_mm": [[-2.2, 0.0], [2.0, 0.8], [0.0, 2.3], [-0.5, -2.2]],
        "lobe_radii_mm": [1.55, 1.45, 1.65, 1.35],
        "cavitation_type": "cluster",
    },
    "pit_oil": {
        "center_mm": [8.0, -8.0],
        "radius_mm": 1.65,
        "cavitation_type": "independent_pit",
        "degradation": "oil_covered",
    },
    "pit_spall": {
        "center_mm": [-4.0, 8.0],
        "radius_mm": 1.75,
        "cavitation_type": "independent_pit",
        "degradation": "adjacent_spall",
    },
    "coating": {
        "center_mm": [0.1, 8.0],
        "radii_mm": [2.55, 1.95],
        "angle_rad": -0.18,
        "cavitation_type": "coating_spall",
    },
    "oil": {
        "polyline_mm": [[5.7, -9.4], [8.0, -8.0], [10.5, -6.2]],
        "width_mm": 0.62,
        "cavitation_type": "oil_streak",
        "degradation": "oil_covered",
    },
    "tiny": {
        "center_mm": [13.0, 5.0],
        "radius_mm": 0.58,
        "cavitation_type": "independent_pit",
        "degradation": "tiny_cavitation",
    },
    "independent": {
        "center_mm": [14.0, -3.0],
        "radius_mm": 1.45,
        "cavitation_type": "independent_pit",
    },
}


VIEW_EXTRA_DEFECTS = {
    0: {
        "center_mm": [-15.0, 0.0],
        "radius_mm": 1.30,
        "cavitation_type": "independent_pit",
    },
    1: {
        "center_mm": [17.0, 10.0],
        "radius_mm": 1.35,
        "cavitation_type": "independent_pit",
    },
}


def _world_axes(config, camera_offset_mm):
    height = int(config["image_height"])
    width = int(config["image_width"])
    focal_x, focal_y = [float(v) for v in config["camera"]["focal_px"]]
    principal_x, principal_y = [float(v) for v in config["camera"]["principal_point_px"]]
    distance = float(config["camera"]["distance_mm"])
    columns = np.arange(width, dtype=np.float64)
    rows = np.arange(height, dtype=np.float64)
    world_x = camera_offset_mm[0] + (columns - principal_x) * distance / focal_x
    world_y = camera_offset_mm[1] + (rows - principal_y) * distance / focal_y
    return np.meshgrid(world_x, world_y)


def _lobed_distance(x, y, center, radius_x, radius_y, angle, phase, irregularity):
    dx = x - center[0]
    dy = y - center[1]
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    rx = dx * cos_a + dy * sin_a
    ry = -dx * sin_a + dy * cos_a
    theta = np.arctan2(ry / radius_y, rx / radius_x)
    base = np.sqrt((rx / radius_x) ** 2 + (ry / radius_y) ** 2)
    boundary = 1.0 + irregularity * (
        0.42 * np.sin(3.0 * theta + phase)
        + 0.23 * np.sin(7.0 * theta + 1.7 * phase)
        + 0.12 * np.cos(11.0 * theta - phase)
    )
    return base / np.maximum(boundary, 0.55), theta


def _make_pit_fields(x, y, spec, seed, common):
    radius = float(spec["radius_mm"])
    irregularity = 0.095 + 0.035 * ((seed % 17) / 16.0)
    phase = (seed % 31) * 0.19
    angle = ((seed % 13) - 6) * 0.035
    elongation = float(spec.get("elongation", 1.0))
    norm, theta = _lobed_distance(
        x,
        y,
        spec["center_mm"],
        radius * elongation,
        radius / max(elongation, 0.8),
        angle,
        phase,
        irregularity,
    )
    mask = norm <= 1.0
    shadow_angle = float(spec.get("shadow_angle_rad", common["shadow_angle_rad"]))
    shadow_x = np.cos(shadow_angle)
    shadow_y = np.sin(shadow_angle)
    nx = (x - spec["center_mm"][0]) / radius
    ny = (y - spec["center_mm"][1]) / radius
    normalized_radius = np.sqrt(nx * nx + ny * ny)
    directional = nx * shadow_x + ny * shadow_y
    return mask, norm, normalized_radius, directional, theta


def _cluster_fields(x, y, seed, common):
    cluster = PART_BASE_DEFECTS["cluster"]
    best_norm = np.full(x.shape, np.inf, dtype=np.float64)
    best_depth_norm = np.full(x.shape, np.inf, dtype=np.float64)
    best_directional = np.zeros(x.shape, dtype=np.float64)
    theta = np.zeros(x.shape, dtype=np.float64)
    for index, (offset, radius) in enumerate(
        zip(cluster["lobe_offsets_mm"], cluster["lobe_radii_mm"])
    ):
        local_spec = {
            "center_mm": [
                cluster["center_mm"][0] + offset[0],
                cluster["center_mm"][1] + offset[1],
            ],
            "radius_mm": radius,
            "shadow_angle_rad": common["shadow_angle_rad"] + (index - 1.5) * 0.11,
        }
        _, norm, normalized_radius, directional, local_theta = _make_pit_fields(
            x, y, local_spec, seed + index * 7, common
        )
        closer = norm < best_norm
        best_norm = np.where(closer, norm, best_norm)
        best_depth_norm = np.where(closer, normalized_radius, best_depth_norm)
        best_directional = np.where(closer, directional, best_directional)
        theta = np.where(closer, local_theta, theta)
    mask = best_norm <= 1.0
    return mask, best_norm, best_depth_norm, best_directional, theta


def _ellipse_field(x, y, spec):
    dx = x - spec["center_mm"][0]
    dy = y - spec["center_mm"][1]
    angle = float(spec.get("angle_rad", 0.0))
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    rx = dx * cos_a + dy * sin_a
    ry = -dx * sin_a + dy * cos_a
    theta = np.arctan2(ry / spec["radii_mm"][1], rx / spec["radii_mm"][0])
    norm = np.sqrt(
        (rx / spec["radii_mm"][0]) ** 2 + (ry / spec["radii_mm"][1]) ** 2
    )
    boundary = 1.0 + 0.055 * np.sin(5.0 * theta + 0.7) + 0.025 * np.cos(9.0 * theta)
    return norm / boundary, theta


def _segment_distance(x, y, p0, p1):
    vx = p1[0] - p0[0]
    vy = p1[1] - p0[1]
    length_squared = vx * vx + vy * vy
    projection = ((x - p0[0]) * vx + (y - p0[1]) * vy) / max(length_squared, 1e-9)
    projection = np.clip(projection, 0.0, 1.0)
    closest_x = p0[0] + projection * vx
    closest_y = p0[1] + projection * vy
    return np.sqrt((x - closest_x) ** 2 + (y - closest_y) ** 2)


def _make_oil_field(x, y, spec):
    distance = np.full(x.shape, np.inf, dtype=np.float64)
    polyline = spec["polyline_mm"]
    for first, second in zip(polyline[:-1], polyline[1:]):
        distance = np.minimum(distance, _segment_distance(x, y, first, second))
    width = float(spec["width_mm"])
    alpha = np.clip((width - distance) / width + 0.28, 0.0, 1.0)
    mask = distance <= width * 0.82
    return mask, alpha


def _base_texture(config, camera_offset_mm, rng):
    x, y = _world_axes(config, camera_offset_mm)
    base = 146.0
    lighting = (
        -3.6 * (x / 31.0)
        + 2.0 * np.sin((y + 4.0) / 13.2)
        - 2.4 * np.cos((x - 3.0) / 17.0)
    )
    brushed = 1.45 * np.sin(0.72 * y + 0.018 * x * x) + 0.55 * np.sin(1.7 * y)
    image = base + lighting + brushed
    image += rng.normal(0.0, 2.1, image.shape)
    return x, y, image


def _paint_pit(image, mask, norm, depth_norm, directional, seed, strength=1.0):
    depth = 28.0 + (seed % 23)
    interior = np.clip(1.0 - 0.62 * np.clip(depth_norm, 0.0, 1.25), 0.08, 1.0)
    shade = np.clip(0.30 + 1.28 * directional, -0.35, 0.88)
    darkening = depth * interior * (0.58 + 0.42 * np.clip(shade, 0.0, 1.2))
    image[mask] -= (darkening * strength)[mask]
    rim = (norm > 0.88) & (norm <= 1.08)
    image[rim] += 2.2 * strength
    return image


def _render_surface(config, part, view_index, rng):
    camera_offset = [float(v) for v in part["views"][view_index]["camera_offset_mm"]]
    x, y, image = _base_texture(config, camera_offset, rng)
    truth_masks = {}
    truth_instances = []
    shadow_angle = -0.82 + 0.13 * ((part["part_seed"] % 7) - 3)
    common = {"shadow_angle_rad": shadow_angle}

    def add_instance(
        physical_id,
        cavitation_type,
        mask,
        parameters,
        surface_center,
        kind,
        degradations,
    ):
        truth_id = "T%04d" % (len(truth_instances) + 1)
        region = np.asarray(mask, dtype=bool)
        if not region.any():
            return
        truth_masks[truth_id] = region
        ys, xs = np.nonzero(region)
        truth_instances.append(
            {
                "truth_id": truth_id,
                "physical_id": physical_id,
                "kind": kind,
                "cavitation_type": cavitation_type,
                "degradations": list(degradations),
                "mask_npz_key": truth_id,
                "mask_png": "truth_masks/%s.png" % truth_id,
                "pixels_yx": mask_area_pixels(region),
                "image_bbox_xyxy": [
                    int(xs.min()),
                    int(ys.min()),
                    int(xs.max()),
                    int(ys.max()),
                ],
                "image_centroid_xy": [
                    round(float(xs.mean()), 4),
                    round(float(ys.mean()), 4),
                ],
                "surface_center_mm": [round(float(v), 4) for v in surface_center],
                "generation_parameters": parameters,
            }
        )

    cluster_mask, cluster_norm, cluster_depth, cluster_directional, _ = _cluster_fields(
        x, y, int(part["part_seed"]), common
    )
    image = _paint_pit(
        image,
        cluster_mask,
        cluster_norm,
        cluster_depth,
        cluster_directional,
        int(part["part_seed"]) + 19,
        strength=1.05,
    )
    cluster_spec = PART_BASE_DEFECTS["cluster"]
    add_instance(
        "%s:cluster:01" % part["part_id"],
        "cluster",
        cluster_mask,
        {
            "center_mm": cluster_spec["center_mm"],
            "lobe_offsets_mm": cluster_spec["lobe_offsets_mm"],
            "lobe_radii_mm": cluster_spec["lobe_radii_mm"],
            "shadow_angle_rad": shadow_angle,
        },
        cluster_spec["center_mm"],
        "cavitation",
        [],
    )

    for key in ("pit_oil", "pit_spall"):
        spec = PART_BASE_DEFECTS[key]
        mask, norm, depth_norm, directional, _ = _make_pit_fields(
            x, y, spec, int(part["part_seed"]) + len(key), common
        )
        image = _paint_pit(
            image, mask, norm, depth_norm, directional, int(part["part_seed"]) + len(key)
        )
        add_instance(
            "%s:%s:01" % (part["part_id"], key),
            spec["cavitation_type"],
            mask,
            {
                "center_mm": spec["center_mm"],
                "radius_mm": spec["radius_mm"],
                "shadow_angle_rad": shadow_angle,
            },
            spec["center_mm"],
            "cavitation",
            [spec["degradation"]],
        )

    coating_spec = PART_BASE_DEFECTS["coating"]
    coating_norm, _ = _ellipse_field(x, y, coating_spec)
    coating_mask = coating_norm <= 1.0
    coat_texture = rng.normal(0.0, 1.3, image.shape)
    coat_delta = -4.2 + 2.0 * np.sin(1.8 * x + 1.2 * y) + coat_texture
    image[coating_mask] += coat_delta[coating_mask]
    coating_edge = (coating_norm > 0.93) & (coating_norm <= 1.0)
    image[coating_edge] += 2.5
    add_instance(
        "%s:coating_spall:01" % part["part_id"],
        "coating_spall",
        coating_mask,
        {
            "center_mm": coating_spec["center_mm"],
            "radii_mm": coating_spec["radii_mm"],
            "contrast_delta": -4.2,
            "adjacent_to": "%s:pit_spall:01" % part["part_id"],
        },
        coating_spec["center_mm"],
        "artifact",
        ["adjacent_spall"],
    )

    oil_spec = PART_BASE_DEFECTS["oil"]
    oil_mask, oil_alpha = _make_oil_field(x, y, oil_spec)
    oil_texture = rng.normal(0.0, 1.0, image.shape)
    image -= oil_alpha * (11.5 + oil_texture)
    image[oil_mask] += (1.8 * np.sin(2.3 * x - 1.6 * y))[oil_mask]
    add_instance(
        "%s:oil_streak:01" % part["part_id"],
        "oil_streak",
        oil_mask,
        {
            "polyline_mm": oil_spec["polyline_mm"],
            "width_mm": oil_spec["width_mm"],
            "covered_cavitation": "%s:pit_oil:01" % part["part_id"],
        },
        [8.0, -8.0],
        "artifact",
        ["oil_covered"],
    )

    for key in ("tiny", "independent"):
        spec = PART_BASE_DEFECTS[key]
        mask, norm, depth_norm, directional, _ = _make_pit_fields(
            x, y, spec, int(part["part_seed"]) + len(key), common
        )
        image = _paint_pit(
            image,
            mask,
            norm,
            depth_norm,
            directional,
            int(part["part_seed"]) + len(key) + 3,
            strength=0.95 if key == "tiny" else 1.0,
        )
        add_instance(
            "%s:%s:01" % (part["part_id"], key),
            spec["cavitation_type"],
            mask,
            {
                "center_mm": spec["center_mm"],
                "radius_mm": spec["radius_mm"],
                "shadow_angle_rad": shadow_angle,
            },
            spec["center_mm"],
            "cavitation",
            [spec["degradation"]] if "degradation" in spec else [],
        )

    extra_spec = VIEW_EXTRA_DEFECTS[view_index]
    extra_mask, extra_norm, extra_depth, extra_directional, _ = _make_pit_fields(
        x,
        y,
        extra_spec,
        int(part["part_seed"]) + 50 + view_index,
        {"shadow_angle_rad": shadow_angle + 0.17},
    )
    image = _paint_pit(
        image,
        extra_mask,
        extra_norm,
        extra_depth,
        extra_directional,
        int(part["part_seed"]) + 50 + view_index,
        strength=1.0,
    )
    add_instance(
        "%s:view_extra_%d" % (part["part_id"], view_index),
        "independent_pit",
        extra_mask,
        {
            "center_mm": extra_spec["center_mm"],
            "radius_mm": extra_spec["radius_mm"],
            "shadow_angle_rad": shadow_angle + 0.17,
            "visible_only_in_view": view_index,
        },
        extra_spec["center_mm"],
        "cavitation",
        [],
    )

    image += rng.normal(0.0, 0.85, image.shape)
    image = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    return image, truth_masks, truth_instances


def generate_sample_dataset(config, output_dir=None):
    """Generate all configured views and their embedded instance truth."""

    root = ensure_dir(output_dir or config["output_dir"])
    images_dir = ensure_dir(os.path.join(root, "images"))
    truth_dir = ensure_dir(os.path.join(root, "truth"))
    manifest = {
        "seed": int(config["seed"]),
        "generator": "cavitation_inspector.generator.v1",
        "image_size_wh": [int(config["image_width"]), int(config["image_height"])],
        "camera": config["camera"],
        "parts": [],
        "views": [],
    }
    for part in config["parts"]:
        part_manifest = {
            "part_id": part["part_id"],
            "part_name": part["part_name"],
            "part_seed": int(part["part_seed"]),
            "views": [],
        }
        for view_index, view in enumerate(part["views"]):
            view_id = view["view_id"]
            dataset_view_id = "%s__%s" % (part["part_id"], view_id)
            generator_seed = (
                int(config["seed"]) + int(part["part_seed"]) * 37 + view_index * 101
            )
            rng = np.random.Generator(np.random.PCG64(generator_seed))
            image, truth_masks, truth_instances = _render_surface(
                config, part, view_index, rng
            )
            image_name = "%s.png" % dataset_view_id
            image_path = os.path.join(images_dir, image_name)
            Image.fromarray(image, mode="L").save(image_path, optimize=False)

            truth_npz_path = os.path.join(truth_dir, "%s_masks.npz" % dataset_view_id)
            np.savez_compressed(truth_npz_path, **truth_masks)
            for truth in truth_instances:
                save_mask_png(
                    os.path.join(truth_dir, truth["mask_png"]),
                    truth_masks[truth["truth_id"]],
                )
            calibration = dict(config["camera"])
            calibration["camera_offset_mm"] = [
                float(v) for v in view["camera_offset_mm"]
            ]
            truth_payload = {
                "dataset_view_id": dataset_view_id,
                "part_id": part["part_id"],
                "part_name": part["part_name"],
                "view_id": view_id,
                "seed": generator_seed,
                "image_path": "images/%s" % image_name,
                "image_size_wh": [int(config["image_width"]), int(config["image_height"])],
                "calibration": calibration,
                "truth_mask_npz": "truth/%s_masks.npz" % dataset_view_id,
                "instances": truth_instances,
            }
            truth_json_path = os.path.join(
                truth_dir, "%s_instances.json" % dataset_view_id
            )
            atomic_write_json(truth_json_path, truth_payload)
            view_entry = {
                "dataset_view_id": dataset_view_id,
                "part_id": part["part_id"],
                "view_id": view_id,
                "image_path": os.path.relpath(image_path, root),
                "truth_path": os.path.relpath(truth_json_path, root),
                "calibration": calibration,
            }
            part_manifest["views"].append(view_entry)
            manifest["views"].append(view_entry)
        manifest["parts"].append(part_manifest)
    manifest_path = os.path.join(root, "dataset.json")
    atomic_write_json(manifest_path, manifest)
    atomic_write_json(os.path.join(root, "generator_config.json"), config)
    return manifest
