from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

import numpy as np

from .config import SOURCE_COLORS
from .displacement import DisplacementMapSet, DisplacementResult
from .stitching import StitchedResult
from .util import ensure_dir, sha256_file, unit_vector, write_json


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, image: np.ndarray) -> Path:
    image = np.asarray(image)
    if image.dtype != np.uint8:
        image = np.clip(image, 0.0, 1.0)
        image = np.round(image * 255.0).astype(np.uint8)
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("PNG image must be HxWx3")
    height, width = image.shape[:2]
    raw = b"".join(b"\x00" + image[row].tobytes(order="C") for row in range(height))
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = signature + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(raw, 9)) + _png_chunk(b"IEND", b"")
    path = Path(path)
    ensure_dir(path.parent)
    path.write_bytes(payload)
    return path


def camera_from_view(view: dict, width: int, height: int) -> dict:
    azimuth = math.radians(float(view["azimuth_deg"]))
    elevation = math.radians(float(view["elevation_deg"]))
    distance = float(view["distance"])
    target = np.asarray(view["target"], dtype=np.float64)
    eye = target + distance * np.array(
        [
            math.cos(elevation) * math.cos(azimuth),
            math.cos(elevation) * math.sin(azimuth),
            math.sin(elevation),
        ],
        dtype=np.float64,
    )
    forward = unit_vector(target - eye)
    world_up = np.array([0.0, 0.0, 1.0])
    right = unit_vector(np.cross(forward, world_up), np.array([1.0, 0.0, 0.0]))
    up = unit_vector(np.cross(right, forward), np.array([0.0, 0.0, 1.0]))
    fov = math.radians(float(view.get("fov_deg", 35.0)))
    focal = 0.5 * height / math.tan(0.5 * fov)
    return {
        "eye": eye,
        "target": target,
        "forward": forward,
        "right": right,
        "up": up,
        "focal": focal,
        "width": width,
        "height": height,
        "fov_deg": float(view.get("fov_deg", 35.0)),
    }


def _project_vertices(vertices: np.ndarray, camera: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    relative = vertices - camera["eye"][None, :]
    x_cam = relative @ camera["right"]
    y_cam = relative @ camera["up"]
    z_cam = relative @ camera["forward"]
    safe_z = np.maximum(z_cam, 1.0e-8)
    screen_x = camera["width"] * 0.5 + camera["focal"] * x_cam / safe_z
    screen_y = camera["height"] * 0.5 - camera["focal"] * y_cam / safe_z
    return np.column_stack([screen_x, screen_y]), z_cam, safe_z


def _prepare_vertex_colors(
    stitched: StitchedResult,
    displacement: DisplacementResult,
    maps: DisplacementMapSet,
    rendering: dict,
) -> np.ndarray:
    base = np.asarray(rendering.get("base_color", [0.64, 0.39, 0.25]), dtype=np.float64)
    colors = np.tile(base[None, :], (stitched.mesh.vertex_count, 1))
    u = displacement.uv[:, 0]
    v = displacement.uv[:, 1]
    mottle = maps.sample(128, u * 1.7 + 0.13, v * 1.15 + 0.31)
    fleck = maps.sample(512, u * 4.0 + 0.07, v * 3.1 + 0.11)
    brightness = np.clip(0.84 + 0.19 * mottle + 0.05 * fleck, 0.62, 1.18)
    colors *= brightness[:, None]

    for patch in stitched.patches:
        indices = stitched.region_vertex_indices[patch.region_id]
        tint = np.asarray(SOURCE_COLORS.get(patch.source_kind, [1.0, 1.0, 1.0]), dtype=np.float64)
        colors[indices] = 0.86 * colors[indices] + 0.14 * tint[None, :] * brightness[indices, None]

    band = stitched.boundary_band_ratio
    marker_color = np.array([0.98, 0.46, 0.10], dtype=np.float64)
    alpha = np.clip(band**1.6, 0.0, 1.0) * 0.62
    colors = (1.0 - alpha[:, None]) * colors + alpha[:, None] * marker_color[None, :]
    return np.clip(colors, 0.0, 1.0)


def render_one_view(
    stitched: StitchedResult,
    displacement: DisplacementResult,
    maps: DisplacementMapSet,
    view: dict,
    rendering: dict,
    out_dir: str | Path,
) -> dict:
    out_dir = ensure_dir(out_dir)
    supersample = max(1, int(rendering.get("supersample", 2)))
    output_size = int(rendering.get("render_size", 512))
    width = height = output_size * supersample
    camera = camera_from_view(view, width, height)
    mesh = displacement.displaced_mesh
    vertices = mesh.vertices
    normals = displacement.normals
    colors = _prepare_vertex_colors(stitched, displacement, maps, rendering)
    faces = mesh.faces
    region_per_face = mesh.face_regions
    band_per_vertex = stitched.boundary_band_ratio

    background_top = np.asarray(
        rendering.get("background", {}).get("top", [0.045, 0.052, 0.058]),
        dtype=np.float64,
    )
    background_bottom = np.asarray(
        rendering.get("background", {}).get("bottom", [0.012, 0.014, 0.017]),
        dtype=np.float64,
    )
    vertical = np.linspace(0.0, 1.0, height, dtype=np.float64)[:, None, None]
    color_buffer = background_top[None, None, :] * (1.0 - vertical) + background_bottom[None, None, :] * vertical
    color_buffer = np.broadcast_to(color_buffer, (height, width, 3)).copy()
    depth_buffer = np.full((height, width), np.inf, dtype=np.float64)
    normal_buffer = np.zeros((height, width, 3), dtype=np.float64)
    region_buffer = np.full((height, width), -1, dtype=np.int16)
    band_buffer = np.zeros((height, width), dtype=np.float64)

    screen, z_cam, safe_z = _project_vertices(vertices, camera)
    view_vector_global = -camera["forward"]
    lights = [
        {
            "direction": unit_vector(np.asarray(light["direction"], dtype=np.float64)),
            "color": np.asarray(light["color"], dtype=np.float64),
            "intensity": float(light["intensity"]),
        }
        for light in rendering.get("lights", [])
    ]
    ambient = np.asarray(rendering.get("ambient", [0.15, 0.13, 0.11]), dtype=np.float64)
    region_lookup = {region: index for index, region in enumerate(sorted(set(region_per_face)))}

    for face_id, face in enumerate(faces):
        z_tri = safe_z[face]
        if np.any(z_tri < 1.0e-5):
            continue
        p0, p1, p2 = screen[face]
        min_x = max(0, int(math.floor(min(float(p0[0]), float(p1[0]), float(p2[0])))))
        max_x = min(width - 1, int(math.ceil(max(float(p0[0]), float(p1[0]), float(p2[0])))))
        min_y = max(0, int(math.floor(min(float(p0[1]), float(p1[1]), float(p2[1])))))
        max_y = min(height - 1, int(math.ceil(max(float(p0[1]), float(p1[1]), float(p2[1])))))
        if min_x > max_x or min_y > max_y:
            continue
        area = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
        if abs(float(area)) < 1.0e-10:
            continue

        xs = np.arange(min_x, max_x + 1, dtype=np.float64) + 0.5
        ys = np.arange(min_y, max_y + 1, dtype=np.float64) + 0.5
        xx, yy = np.meshgrid(xs, ys)
        edge0 = (p1[0] - p0[0]) * (yy - p0[1]) - (p1[1] - p0[1]) * (xx - p0[0])
        edge1 = (p2[0] - p1[0]) * (yy - p1[1]) - (p2[1] - p1[1]) * (xx - p1[0])
        edge2 = (p0[0] - p2[0]) * (yy - p2[1]) - (p0[1] - p2[1]) * (xx - p2[0])
        inside = (edge0 >= -1.0e-8) & (edge1 >= -1.0e-8) & (edge2 >= -1.0e-8)
        if not np.any(inside):
            inside = (edge0 <= 1.0e-8) & (edge1 <= 1.0e-8) & (edge2 <= 1.0e-8)
        if not np.any(inside):
            continue
        if abs(float(area)) < 1.0e-10:
            continue
        b0 = edge1 / area
        b1 = edge2 / area
        b2 = edge0 / area
        inv_z = b0 / z_tri[0] + b1 / z_tri[1] + b2 / z_tri[2]
        valid = inside & (inv_z > 1.0e-12)
        if not np.any(valid):
            continue
        depth = 1.0 / inv_z
        local_depth = depth_buffer[min_y : max_y + 1, min_x : max_x + 1]
        update = valid & (depth < local_depth)
        if not np.any(update):
            continue

        w0 = (b0 / z_tri[0]) / inv_z
        w1 = (b1 / z_tri[1]) / inv_z
        w2 = (b2 / z_tri[2]) / inv_z
        weights = np.stack([w0, w1, w2], axis=-1)
        local_normals = weights @ normals[face]
        normal_length = np.linalg.norm(local_normals, axis=2)
        local_normals /= np.maximum(normal_length[:, :, None], 1.0e-12)
        local_colors = weights @ colors[face]
        local_band = weights @ band_per_vertex[face]
        centroid = vertices[face].mean(axis=0)
        view_direction = unit_vector(camera["eye"] - centroid)
        facing = np.sum(local_normals * view_direction[None, None, :], axis=2)
        local_normals[facing < 0.0] *= -1.0

        box_height = max_y - min_y + 1
        box_width = max_x - min_x + 1
        diffuse = np.zeros((box_height, box_width, 3), dtype=np.float64)
        specular = np.zeros_like(diffuse)
        half_vector = unit_vector(-camera["forward"] + unit_vector(camera["eye"] - centroid))
        for light in lights:
            lambert = np.clip(
                np.sum(local_normals * light["direction"][None, None, :], axis=2), 0.0, 1.0
            )
            diffuse += lambert[:, :, None] * (
                light["intensity"] * light["color"][None, None, :]
            )
            spec = np.power(
                np.clip(
                    np.sum(local_normals * half_vector[None, None, :], axis=2), 0.0, 1.0
                ),
                34.0,
            )
            specular += spec[:, :, None] * (
                0.16 * light["intensity"] * light["color"][None, None, :]
            )
        local_rgb = local_colors * (ambient[None, None, :] + diffuse) + specular
        local_rgb = np.clip(local_rgb, 0.0, 1.0)

        region_id = int(region_lookup[str(region_per_face[face_id])])
        rows = np.arange(min_y, max_y + 1)[:, None]
        cols = np.arange(min_x, max_x + 1)[None, :]
        color_buffer[min_y : max_y + 1, min_x : max_x + 1][update] = local_rgb[update]
        depth_buffer[min_y : max_y + 1, min_x : max_x + 1][update] = depth[update]
        normal_buffer[min_y : max_y + 1, min_x : max_x + 1][update] = local_normals[update]
        region_buffer[min_y : max_y + 1, min_x : max_x + 1][update] = region_id
        band_buffer[min_y : max_y + 1, min_x : max_x + 1][update] = local_band[update]

    gamma = np.where(
        color_buffer <= 0.0031308,
        12.92 * color_buffer,
        1.055 * np.power(np.maximum(color_buffer, 0.0), 1.0 / 2.4) - 0.055,
    )
    if supersample > 1:
        image = gamma.reshape(output_size, supersample, output_size, supersample, 3).mean(axis=(1, 3))
        depth_out = depth_buffer.reshape(
            output_size, supersample, output_size, supersample
        ).min(axis=(1, 3))
        normal_blocks = normal_buffer.reshape(
            output_size, supersample, output_size, supersample, 3
        )
        normal_out = normal_blocks.mean(axis=(1, 3))
        lengths = np.linalg.norm(normal_out, axis=2)
        normal_out /= np.maximum(lengths[:, :, None], 1.0e-12)
        band_out = band_buffer.reshape(
            output_size, supersample, output_size, supersample
        ).max(axis=(1, 3))
    else:
        image = gamma
        depth_out = depth_buffer
        normal_out = normal_buffer
        band_out = band_buffer

    view_id = str(view["view_id"])
    image_path = out_dir / f"render_{view_id}.png"
    depth_path = out_dir / f"render_{view_id}_depth.npy"
    normal_path = out_dir / f"render_{view_id}_normal.npy"
    band_path = out_dir / f"render_{view_id}_band_mask.png"
    write_png(image_path, image)
    np.save(depth_path, depth_out.astype(np.float32))
    np.save(normal_path, normal_out.astype(np.float32))
    band_image = np.zeros((*band_out.shape, 3), dtype=np.float64)
    band_image[:, :, 0] = np.clip(band_out, 0.0, 1.0)
    band_image[:, :, 1] = np.clip(band_out*0.5, 0.0, 1.0)
    band_image[:, :, 2] = np.clip(0.10 * band_out, 0.0, 1.0)
    write_png(band_path, band_image)

    used_region_ids = np.unique(region_buffer[region_buffer >= 0])
    reverse_region_lookup = {value: key for key, value in region_lookup.items()}
    visible_regions = [
        reverse_region_lookup[int(value)]
        for value in used_region_ids
        if int(value) in reverse_region_lookup and reverse_region_lookup[int(value)] != "original"
    ]
    covered = np.isfinite(depth_out)
    record = {
        "view_id": view_id,
        "width": output_size,
        "height": output_size,
        "supersample": supersample,
        "camera": view,
        "image_file": image_path.name,
        "image_sha256": sha256_file(image_path),
        "depth_file": depth_path.name,
        "depth_sha256": sha256_file(depth_path),
        "normal_file": normal_path.name,
        "normal_sha256": sha256_file(normal_path),
        "band_mask_file": band_path.name,
        "band_mask_sha256": sha256_file(band_path),
        "visible_regions": visible_regions,
        "covered_pixel_count": int(np.count_nonzero(covered)),
        "coverage_ratio": float(np.mean(covered)),
        "band_widths": stitched.band_widths,
        "normal_constraint_strength": float(
            stitched.patches[0].normal_constraint_strength
        )
        if stitched.patches
        else 0.0,
        "unified_displacement_sampling": True,
        "normals_recomputed_after_displacement": True,
        "transition_band_overlay": True,
        "depth_precision": "float32 ndarray, camera-space depth",
        "normal_precision": "float32 ndarray, world-space unit normals",
    }
    write_json(out_dir / f"render_{view_id}_meta.json", record)
    return record


def render_views(
    stitched: StitchedResult,
    displacement: DisplacementResult,
    maps: DisplacementMapSet,
    config: dict,
    out_dir: str | Path,
    *,
    view_ids: list[str] | None = None,
) -> dict[str, dict]:
    rendering = dict(config["rendering"])
    rendering["render_size"] = int(config["sample"].get("render_size", 512))
    requested = set(view_ids) if view_ids is not None else None
    records: dict[str, dict] = {}
    for view in rendering["views"]:
        if requested is not None and view["view_id"] not in requested:
            continue
        records[view["view_id"]] = render_one_view(
            stitched,
            displacement,
            maps,
            view,
            rendering,
            out_dir,
        )
    return records
