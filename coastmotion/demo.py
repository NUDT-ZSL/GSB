from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .geometry import CLASS_REVETMENT, CLASS_SEA, CLASS_VEGETATION


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _coast_pixels(
    width: int,
    height: int,
    year_offset: int,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    xs = np.arange(width, dtype=np.float32)
    ys = np.arange(height, dtype=np.float32)
    grid_x, grid_y = np.meshgrid(xs, ys)

    base = 0.43 + 0.012 * year_offset
    slope = -0.035
    shore = (
        height * base
        + slope * (grid_x - width * 0.5)
        + height * 0.055 * np.sin(grid_x / max(32.0, width / 7.0) + seed * 0.37)
        + height * 0.012 * np.sin(grid_x / max(12.0, width / 31.0) + 0.8)
    )
    distance = grid_y - shore

    image = np.empty((height, width, 3), dtype=np.float32)
    # Turbid coastal water with wave crests.
    water_base = np.stack(
        (
            36 + 10 * (grid_y / height),
            89 + 17 * (grid_y / height),
            128 + 15 * (grid_y / height),
        ),
        axis=2,
    )
    wave = (
        5.0 * np.sin(grid_y * 0.22 + grid_x * 0.016)
        + 2.8 * np.sin(grid_y * 0.47 - grid_x * 0.009)
        + rng.normal(0.0, 2.0, size=(height, width))
    )
    image[:] = water_base + wave[:, :, None] * np.asarray([0.7, 0.9, 1.0], dtype=np.float32)

    # Land vegetation with mottling and a few darker scrub patches.
    vegetation = np.stack(
        (
            58 + 13 * np.sin(grid_x * 0.014 + seed),
            104 + 18 * np.sin(grid_y * 0.018 + grid_x * 0.006),
            57 + 16 * np.cos(grid_x * 0.011 + grid_y * 0.004),
        ),
        axis=2,
    )
    mottle = rng.normal(0.0, 7.0, size=(height, width))
    vegetation += mottle[:, :, None]
    image[distance >= 16.0] = vegetation[distance >= 16.0]

    # Hard revetment band with concrete blocks and expansion joints.
    band = (distance >= 0.0) & (distance < 16.0)
    concrete = (
        122
        + 11 * np.sin(grid_x * 0.19)
        + 5 * np.sin(grid_y * 0.32)
        + rng.normal(0.0, 2.2, size=(height, width))
    )
    image[band] = np.stack((concrete, concrete * 0.98, concrete * 0.93), axis=2)[band]
    joint = band & (np.mod(grid_x, 42.0) < 2.0)
    image[joint] *= 0.78

    # A thin wet interface and small riprap blocks.
    interface = (distance >= -2.5) & (distance < 0.0)
    image[interface] = np.asarray([151, 147, 128], dtype=np.float32)
    rock_mask = (distance >= 2.0) & (distance < 26.0) & (rng.random((height, width)) < 0.007)
    image[rock_mask] = np.asarray([88, 85, 79], dtype=np.float32)

    classes = np.full((height, width), CLASS_VEGETATION, dtype=np.uint8)
    classes[distance < 0.0] = CLASS_SEA
    classes[band] = CLASS_REVETMENT

    # A footpath helps the reviewer see that land texture does not flow into
    # the sea-side extension.
    path_center = height * 0.72 + 18 * np.sin(grid_x / max(40.0, width / 8.0) + 0.5)
    path = np.abs(grid_y - path_center) < 2.2
    image[path] = np.asarray([159, 143, 104], dtype=np.float32)
    return np.clip(image, 0, 255).astype(np.uint8), classes, shore


def _save_sketch(
    path: Path,
    width: int,
    height: int,
    year_offset: int,
    pan_px: int,
    seed: int,
) -> tuple[list[dict[str, Any]], dict[str, str], list[float]]:
    world_x0 = width - 2
    world_x1 = width + pan_px + 48
    world_y0 = 0.0
    world_y1 = float(height)
    sketch_width = max(32, min(512, int(round((world_x1 - world_x0) / 2.0))))
    sketch_height = max(24, min(256, int(round((world_y1 - world_y0) / 4.0))))
    xs = np.linspace(world_x0, world_x1, sketch_width, dtype=np.float32)
    ys = np.linspace(world_y0, world_y1, sketch_height, dtype=np.float32)
    grid_x, grid_y = np.meshgrid(xs, ys)
    base = 0.43 + 0.012 * year_offset
    slope = -0.035
    shore = (
        height * base
        + slope * (grid_x - width * 0.5)
        + height * 0.055 * np.sin(grid_x / max(32.0, width / 7.0) + seed * 0.37)
        + height * 0.012 * np.sin(grid_x / max(12.0, width / 31.0) + 0.8)
    )
    distance = grid_y - shore
    image = np.zeros((sketch_height, sketch_width, 3), dtype=np.uint8)
    image[:] = np.asarray([34, 99, 145], dtype=np.uint8)
    image[distance >= 16.0] = np.asarray([57, 102, 55], dtype=np.uint8)
    band = (distance >= 0.0) & (distance < 16.0)
    image[band] = np.asarray([118, 116, 108], dtype=np.uint8)
    Image.fromarray(image, mode="RGB").save(path)

    extension_points: list[dict[str, Any]] = []
    for index, x in enumerate(np.linspace(width + 8, world_x1, 5)):
        y = (
            height * base
            + slope * (x - width * 0.5)
            + height * 0.055 * np.sin(x / max(32.0, width / 7.0) + seed * 0.37)
            + height * 0.012 * np.sin(x / max(12.0, width / 31.0) + 0.8)
        )
        extension_points.append({"id": f"E{index + 1:02d}", "x": float(x), "y": float(y)})
    legend = {
        "#226391": "sea",
        "#396637": "vegetation",
        "#76746c": "revetment",
    }
    return extension_points, legend, [world_x0, world_y0, world_x1, world_y1]


def write_demo_batch(
    path: str | Path,
    *,
    sequence_count: int = 3,
    width: int = 1024,
    height: int = 768,
    frames: int = 90,
    fps: float = 30.0,
    pan_px: int | None = None,
    anomalies: bool = False,
    seed: int = 7,
) -> dict[str, Any]:
    path = Path(path).expanduser().resolve()
    root = path.parent
    images_dir = root / "images"
    sketches_dir = root / "sketches"
    images_dir.mkdir(parents=True, exist_ok=True)
    sketches_dir.mkdir(parents=True, exist_ok=True)
    if pan_px is None:
        pan_px = max(24, min(120, int(round(width * 0.12))))

    sequences: list[dict[str, Any]] = []
    for index in range(sequence_count):
        segment_index = index // max(1, min(6, sequence_count))
        year = 2021 + (index % 6)
        year_offset = (year - 2021) % 6
        segment_id = f"SEG-COAST-{segment_index + 1:02d}"
        sequence_id = f"{segment_id}-{year}"
        image_name = f"{sequence_id}.png"
        sketch_name = f"{sequence_id}_sketch.png"
        rgb, _, shore = _coast_pixels(width, height, year_offset, seed + index)
        image_path = images_dir / image_name
        Image.fromarray(rgb, mode="RGB").save(image_path)

        control_points = []
        point_count = 9
        for point_index, x in enumerate(np.linspace(4, width - 5, point_count)):
            # ``shore`` is a full grid; read the value for the requested column
            # and any row (the curve is constant down a column).
            y = float(shore[max(0, min(height - 1, int(round(height * 0.5)))), int(round(x))])
            control_points.append({"id": f"S{point_index + 1:02d}", "x": float(x), "y": y})

        extension_points, legend, sketch_bbox = _save_sketch(
            sketches_dir / sketch_name,
            width,
            height,
            year_offset,
            pan_px,
            seed + index,
        )
        motion_text = (
            f"镜头向右平移 {pan_px} 像素，轻微上仰 2 度，"
            f"共 {frames} 帧，{fps:g} fps。"
        )
        sequence: dict[str, Any] = {
            "sequence_id": sequence_id,
            "segment_id": segment_id,
            "year": year,
            "image": f"images/{image_name}",
            "camera": {
                "width_px": width,
                "height_px": height,
                "focal_px": 1100.0,
                "gsd_m_per_px": 0.18,
                "ground_sample_distance_m": 0.18,
                "heading_deg": 0.0,
                "pitch_deg": 0.0,
                "sea_side": "top",
                "position": [121.31, 31.18, 220.0],
            },
            "motion": {
                "text": motion_text,
                "direction": "right",
                "translation_px": pan_px,
                "frames": frames,
                "fps": fps,
                "pitch_start_deg": 0.0,
                "pitch_end_deg": 2.0,
            },
            "shoreline_control_points": control_points,
            "extrapolation_sketch": {
                "image": f"sketches/{sketch_name}",
                "bbox": sketch_bbox,
                "legend": legend,
                "shoreline_extension": extension_points,
            },
            "revetment_width_px": 16,
            "title": f"{segment_id} {year} 年岸段复核",
        }
        if anomalies and index == 0:
            sequence["render_anomaly"] = {
                "frame": min(frames - 1, max(1, frames // 3)),
                "brightness_offset": 15.0,
            }
        sequences.append(sequence)

    payload = {
        "schema_version": "coastmotion-batch/1.0",
        "name": "coastal annual review demo",
        "sequences": sequences,
    }
    _write_json(path, payload)
    return payload
