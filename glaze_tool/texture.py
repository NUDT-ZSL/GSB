"""Bounding-box texture projection backed by Pillow."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .io_utils import write_json, write_jsonl
from .shape import Mesh


def _projection_axes(vertices: np.ndarray) -> tuple[int, int]:
    spans = np.max(vertices, axis=0) - np.min(vertices, axis=0)
    order = np.argsort(spans)[::-1]
    return int(order[0]), int(order[1])


def _barycentric(
    point: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    c: np.ndarray,
) -> tuple[float, float, float]:
    v0 = b - a
    v1 = c - a
    v2 = point - a
    denominator = v0[0] * v1[1] - v1[0] * v0[1]
    if abs(float(denominator)) <= 1e-14:
        return -1.0, -1.0, -1.0
    inverse = 1.0 / float(denominator)
    weight_b = (v2[0] * v1[1] - v1[0] * v2[1]) * inverse
    weight_c = (v0[0] * v2[1] - v2[0] * v0[1]) * inverse
    weight_a = 1.0 - weight_b - weight_c
    return float(weight_a), float(weight_b), float(weight_c)


def export_texture(
    mesh: Mesh,
    colors: np.ndarray,
    png_path: str | Path,
    map_path: str | Path,
    samples_path: str | Path,
    max_size: int = 160,
) -> dict[str, Any]:
    max_size = max(8, int(max_size))
    axis_u, axis_v = _projection_axes(mesh.vertices)
    projected = mesh.vertices[:, [axis_u, axis_v]]
    bbox_min = np.min(projected, axis=0)
    bbox_max = np.max(projected, axis=0)
    spans = np.maximum(bbox_max - bbox_min, 1e-9)
    if spans[0] >= spans[1]:
        width = max_size
        height = max(2, int(round(max_size * spans[1] / spans[0])))
    else:
        height = max_size
        width = max(2, int(round(max_size * spans[0] / spans[1])))

    pixel_coords = np.empty_like(projected)
    pixel_coords[:, 0] = ((projected[:, 0] - bbox_min[0]) / spans[0]) * width - 0.5
    pixel_coords[:, 1] = ((projected[:, 1] - bbox_min[1]) / spans[1]) * height - 0.5

    image = np.zeros((height, width, 4), dtype=np.uint8)
    face_ids = np.full((height, width), -1, dtype=np.int64)
    barycentric_map = np.zeros((height, width, 3), dtype=np.float64)
    covered = np.zeros((height, width), dtype=bool)
    samples: list[dict[str, Any]] = []
    colors_float = colors.astype(np.float64)

    for face_index, face in enumerate(mesh.faces):
        a, b, c = (int(item) for item in face)
        pa, pb, pc = pixel_coords[a], pixel_coords[b], pixel_coords[c]
        min_x = max(0, int(np.floor(np.min([pa[0], pb[0], pc[0]]))))
        max_x = min(width - 1, int(np.ceil(np.max([pa[0], pb[0], pc[0]]))))
        min_y = max(0, int(np.floor(np.min([pa[1], pb[1], pc[1]]))))
        max_y = min(height - 1, int(np.ceil(np.max([pa[1], pb[1], pc[1]]))))
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                point = np.asarray([x + 0.5, y + 0.5], dtype=np.float64)
                wa, wb, wc = _barycentric(point, pa, pb, pc)
                if wa < -1e-9 or wb < -1e-9 or wc < -1e-9:
                    continue
                rgb_float = (
                    wa * colors_float[a] + wb * colors_float[b] + wc * colors_float[c]
                )
                rgb = np.clip(np.rint(rgb_float), 0, 255).astype(np.uint8)
                image_row = height - 1 - y
                image[image_row, x, :3] = rgb
                image[image_row, x, 3] = 255
                face_ids[y, x] = face_index
                barycentric_map[y, x] = [wa, wb, wc]
                covered[y, x] = True
                samples.append(
                    {
                        "image_x": x,
                        "image_y": image_row,
                        "raster_y": y,
                        "face": face_index,
                        "vertices": [a, b, c],
                        "barycentric": [wa, wb, wc],
                        "vertex_colors": [colors[a].tolist(), colors[b].tolist(), colors[c].tolist()],
                        "rgb": rgb.tolist(),
                    }
                )

    png = Path(png_path)
    png.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image, mode="RGBA").save(png)

    vertex_mapping: list[dict[str, Any]] = []
    for vertex_index in range(mesh.vertex_count):
        vertex_mapping.append(
            {
                "vertex": vertex_index,
                "world": mesh.vertices[vertex_index].tolist(),
                "uv01": [
                    float((projected[vertex_index, 0] - bbox_min[0]) / spans[0]),
                    float((projected[vertex_index, 1] - bbox_min[1]) / spans[1]),
                ],
                "pixel_center_xy": pixel_coords[vertex_index].tolist(),
                "color": colors[vertex_index].tolist(),
            }
        )

    mapping = {
        "schema": "glaze-texture-map/v1",
        "png": str(png),
        "samples_jsonl": str(samples_path),
        "size": {"width": width, "height": height},
        "projection_axes": {"u": axis_u, "v": axis_v},
        "bbox": {"min": bbox_min.tolist(), "max": bbox_max.tolist(), "span": spans.tolist()},
        "pixel_mapping": {
            "raster_origin": "lower-left",
            "image_origin": "upper-left",
            "pixel_mapping_formula": "p=(world-bbox_min)/bbox_span*size-0.5",
        },
        "vertex_mapping": vertex_mapping,
        "covered_pixel_count": len(samples),
        "covered_fraction": float(np.mean(covered)),
        "uncovered_rgba": [0, 0, 0, 0],
    }
    write_json(map_path, mapping)
    write_jsonl(samples_path, samples)
    return mapping

