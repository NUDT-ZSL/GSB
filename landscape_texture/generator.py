from __future__ import annotations

import math
from typing import Any

import numpy as np

from .cameras import camera_axes, make_camera
from .schema import FORMAT_VERSION, write_json
from .terrain import compute_aspect_slope, grid_axes
from pathlib import Path

SPECIES_CATALOG = [
    {"species": "camphor", "name": "香樟", "base_color": [46, 104, 58], "height_range": [8.0, 14.0]},
    {"species": "osmanthus", "name": "桂花", "base_color": [58, 122, 67], "height_range": [3.0, 6.0]},
    {"species": "ginkgo", "name": "银杏", "base_color": [176, 158, 58], "height_range": [9.0, 16.0]},
    {"species": "pine", "name": "马尾松", "base_color": [31, 82, 55], "height_range": [10.0, 18.0]},
    {"species": "maple", "name": "枫香", "base_color": [158, 74, 48], "height_range": [7.0, 13.0]},
    {"species": "shrub", "name": "毛鹃", "base_color": [72, 132, 74], "height_range": [0.8, 2.2]},
    {"species": "bamboo", "name": "竹林", "base_color": [84, 142, 72], "height_range": [5.0, 10.0]},
    {"species": "grass", "name": "草地", "base_color": [104, 150, 72], "height_range": [0.2, 0.8]},
]
SPECIES_BY_KEY = {item["species"]: item for item in SPECIES_CATALOG}


def _sun_records() -> list[dict[str, Any]]:
    records = []
    for hour in [7, 9, 11, 13, 15, 17]:
        progress = (hour - 7) / 10.0
        azimuth = 90.0 + 180.0 * progress
        intensity = round(0.18 + 0.82 * math.sin(math.pi * (hour - 6) / 12.0), 3)
        records.append(
            {
                "hour": hour,
                "azimuth_deg": round(azimuth, 3),
                "altitude_deg": round(12.0 + 58.0 * math.sin(math.pi * (hour - 6) / 12.0), 2),
                "intensity": intensity,
                "duration_hours": 1.0,
            }
        )
    return records


def _regular_cameras() -> list[dict[str, Any]]:
    return [
        make_camera("front", "正视", (0.0, -165.0, 64.0), (0.0, 0.0, 2.0), 1280, 800, fov_y_deg=42.0),
        make_camera("left_oblique", "左斜", (-128.0, -108.0, 60.0), (0.0, 0.0, 2.0), 1280, 800, fov_y_deg=45.0),
        make_camera("right_oblique", "右斜", (128.0, -108.0, 60.0), (0.0, 0.0, 2.0), 1280, 800, fov_y_deg=45.0),
        make_camera("overhead", "俯瞰", (0.0, 0.0, 175.0), (0.0, 0.0, 0.0), 1024, 1024, fov_y_deg=55.0, up_hint=(0.0, 1.0, 0.0)),
    ]


def _occluder_cameras() -> list[dict[str, Any]]:
    return [
        make_camera("front", "正视近景", (0.0, -62.0, 11.0), (0.0, 0.0, 2.0), 960, 720, fov_y_deg=50.0),
        make_camera("left_oblique", "左斜近景", (-48.0, -42.0, 26.0), (0.0, 0.0, 1.5), 960, 720, fov_y_deg=50.0),
        make_camera("right_oblique", "右斜近景", (48.0, -42.0, 26.0), (0.0, 0.0, 1.5), 960, 720, fov_y_deg=50.0),
        make_camera("overhead", "俯瞰", (0.0, 0.0, 95.0), (0.0, 0.0, 0.0), 800, 800, fov_y_deg=55.0, up_hint=(0.0, 1.0, 0.0)),
    ]


def generate_regular_sample(seed: int = 20261208, scheme_id: str = "garden-regular") -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    block_rows = block_cols = 60
    cells_per_block = 4
    height = width = block_rows * cells_per_block
    extent = [-60.0, 60.0, -60.0, 60.0]
    xs, ys, _, _ = grid_axes(extent, height, width)
    x_grid, y_grid = np.meshgrid(xs, ys)
    phase = (seed % 97) / 97.0 * 2.0 * math.pi
    elevation = (
        3.0
        + 1.8 * np.sin(x_grid / 24.0 + phase) * np.cos(y_grid / 31.0)
        + 0.9 * np.sin((x_grid + y_grid) / 14.0 + phase)
        + 0.018 * y_grid
    )
    aspect, _ = compute_aspect_slope(elevation, extent)

    vegetation: list[dict[str, Any]] = []
    edge_x = -20.0
    edge_y = -6.0 + 14.0 * math.sin(edge_x / 24.0 + 0.6)
    vegetation.append(
        {
            "id": "V_EDGE_FOREST_01",
            "species": "camphor",
            "x": edge_x,
            "y": edge_y,
            "radius": 5.2,
            "density": 0.58,
            "height_m": 8.5,
            "role": "forest_edge_modification_target",
            "base_color": SPECIES_BY_KEY["camphor"]["base_color"],
        }
    )

    species_choices = ["camphor", "pine", "osmanthus", "maple", "ginkgo", "shrub", "bamboo"]
    probabilities = [0.22, 0.18, 0.15, 0.10, 0.08, 0.17, 0.10]
    for index in range(112):
        x = float(rng.uniform(-52.0, 52.0))
        center_y = -12.0 + 18.0 * math.sin(x / 26.0 + 0.5)
        y = float(np.clip(center_y + rng.normal(0.0, 7.0), -55.0, 55.0))
        species = str(rng.choice(species_choices, p=probabilities))
        catalog = SPECIES_BY_KEY[species]
        height_range = catalog["height_range"]
        vegetation.append(
            {
                "id": f"V_GEN_{index + 1:04d}",
                "species": species,
                "x": round(x, 3),
                "y": round(y, 3),
                "radius": round(float(rng.uniform(2.2, 5.8)), 3),
                "density": round(float(rng.uniform(0.42, 0.95)), 3),
                "height_m": round(float(rng.uniform(height_range[0], height_range[1])), 2),
                "role": "generated_vegetation",
                "base_color": catalog["base_color"],
            }
        )

    for index in range(26):
        species = "grass" if index % 3 else "shrub"
        catalog = SPECIES_BY_KEY[species]
        vegetation.append(
            {
                "id": f"V_LAWN_{index + 1:03d}",
                "species": species,
                "x": round(float(rng.uniform(-57.0, 57.0)), 3),
                "y": round(float(rng.uniform(-57.0, 57.0)), 3),
                "radius": round(float(rng.uniform(1.4, 3.2)), 3),
                "density": round(float(rng.uniform(0.50, 0.92)), 3),
                "height_m": round(float(rng.uniform(catalog["height_range"][0], catalog["height_range"][1])), 2),
                "role": "lawn_or_shrub",
                "base_color": catalog["base_color"],
            }
        )

    return {
        "format_version": FORMAT_VERSION,
        "sample_kind": "regular_thousands_blocks",
        "scheme_id": scheme_id,
        "seed": int(seed),
        "steps": 8,
        "tile_size": 16,
        "block_grid": [block_rows, block_cols],
        "texture_style": "procedural",
        "species_vocabulary": [item["species"] for item in SPECIES_CATALOG],
        "species_catalog": SPECIES_CATALOG,
        "terrain": {
            "extent": extent,
            "elevation": elevation.tolist(),
            "aspect": aspect.tolist(),
        },
        "vegetation": vegetation,
        "sun": _sun_records(),
        "cameras": _regular_cameras(),
        "occluders": [],
        "description": "固定种子生成的常规园林场地：60x60=3600 个纹理块，含四个设计视角。",
    }


def generate_occluder_sample(seed: int = 20261208, scheme_id: str = "garden-occluder-close") -> dict[str, Any]:
    rng = np.random.default_rng(seed + 17)
    block_rows = block_cols = 24
    cells_per_block = 4
    height = width = block_rows * cells_per_block
    extent = [-42.0, 42.0, -42.0, 42.0]
    xs, ys, _, _ = grid_axes(extent, height, width)
    x_grid, y_grid = np.meshgrid(xs, ys)
    elevation = 1.6 + 0.9 * np.sin(x_grid / 12.0) * np.cos(y_grid / 15.0) + 0.35 * np.sin((x_grid - y_grid) / 7.0)
    aspect, _ = compute_aspect_slope(elevation, extent)

    vegetation: list[dict[str, Any]] = []
    choices = ["camphor", "pine", "shrub", "bamboo", "osmanthus", "grass"]
    probabilities = [0.20, 0.18, 0.24, 0.12, 0.14, 0.12]
    for index in range(48):
        species = str(rng.choice(choices, p=probabilities))
        catalog = SPECIES_BY_KEY[species]
        height_range = catalog["height_range"]
        vegetation.append(
            {
                "id": f"V_OCC_{index + 1:03d}",
                "species": species,
                "x": round(float(rng.uniform(-36.0, 36.0)), 3),
                "y": round(float(rng.uniform(-36.0, 36.0)), 3),
                "radius": round(float(rng.uniform(1.8, 4.2)), 3),
                "density": round(float(rng.uniform(0.45, 0.95)), 3),
                "height_m": round(float(rng.uniform(height_range[0], height_range[1])), 2),
                "base_color": catalog["base_color"],
            }
        )

    occluders = [
        {
            "id": "OCC_PAVILION_BODY",
            "type": "box",
            "center": [0.0, -25.0, 3.2],
            "size": [22.0, 11.0, 6.4],
            "color": [166, 150, 126],
            "role": "large_close_occluder",
        },
        {
            "id": "OCC_PAVILION_ROOF",
            "type": "box",
            "center": [0.0, -25.0, 6.9],
            "size": [25.0, 14.0, 1.2],
            "color": [92, 80, 68],
            "role": "large_close_occluder_roof",
        },
        {
            "id": "OCC_BOUNDARY_WALL",
            "type": "box",
            "center": [20.0, -18.0, 1.1],
            "size": [16.0, 1.0, 2.2],
            "color": [178, 168, 150],
            "role": "near_wall",
        },
    ]

    return {
        "format_version": FORMAT_VERSION,
        "sample_kind": "occluder_close_view",
        "scheme_id": scheme_id,
        "seed": int(seed),
        "steps": 8,
        "tile_size": 32,
        "block_grid": [block_rows, block_cols],
        "texture_style": "procedural",
        "species_vocabulary": [item["species"] for item in SPECIES_CATALOG],
        "species_catalog": SPECIES_CATALOG,
        "terrain": {"extent": extent, "elevation": elevation.tolist(), "aspect": aspect.tolist()},
        "vegetation": vegetation,
        "sun": _sun_records(),
        "cameras": _occluder_cameras(),
        "occluders": occluders,
        "description": "固定种子生成的含大遮挡体近景场地：24x24 纹理块、近景亭体与四视角相机。",
    }


def generate_analytic_sample(seed: int = 42, scheme_id: str = "acceptance-analytic") -> dict[str, Any]:
    extent = [0.0, 4.0, 0.0, 4.0]
    camera_rotation, camera_translation = camera_axes((2.0, 2.0, 10.0), (2.0, 2.0, 0.0), (0.0, 1.0, 0.0))
    camera = {
        "id": "overhead",
        "name": "解析俯瞰",
        "width": 4,
        "height": 4,
        "intrinsic_matrix": [[10.0, 0.0, 2.0], [0.0, 10.0, 2.0], [0.0, 0.0, 1.0]],
        "extrinsic_R": camera_rotation.tolist(),
        "extrinsic_t": camera_translation.tolist(),
        "position": [2.0, 2.0, 10.0],
        "target": [2.0, 2.0, 0.0],
        "up_hint": [0.0, 1.0, 0.0],
        "coordinate_convention": "analytic_identity_at_pixel_centers",
    }
    return {
        "format_version": FORMAT_VERSION,
        "sample_kind": "single_vegetation_analytic",
        "scheme_id": scheme_id,
        "seed": int(seed),
        "steps": 3,
        "tile_size": 4,
        "block_grid": [1, 1],
        "texture_style": "analytic",
        "species_vocabulary": ["analytic_pine"],
        "species_catalog": [{"species": "analytic_pine", "name": "解析松", "base_color": [42, 110, 64]}],
        "terrain": {
            "extent": extent,
            "elevation": np.zeros((4, 4), dtype=np.float64).tolist(),
            "aspect": np.full((4, 4), 90.0, dtype=np.float64).tolist(),
        },
        "vegetation": [
            {
                "id": "V_ANALYTIC_SINGLE",
                "species": "analytic_pine",
                "shape": "rect",
                "bounds": [0.0, 0.0, 4.0, 4.0],
                "density": 1.0,
                "base_color": [42, 110, 64],
                "role": "single_known_vegetation_texture",
            }
        ],
        "sun": [{"hour": 12, "azimuth_deg": 90.0, "intensity": 1.0, "duration_hours": 1.0}],
        "cameras": [camera],
        "occluders": [],
        "description": "人工构造的单一植被解析样本，用于核对坡向、日照分量和重投影颜色。",
    }


def generate_sample(kind: str = "regular", seed: int = 20261208, scheme_id: str | None = None) -> dict[str, Any]:
    kind_normalized = kind.lower().replace("-", "_")
    if kind_normalized in {"regular", "thousands", "regular_thousands_blocks"}:
        return generate_regular_sample(seed=seed, scheme_id=scheme_id or "garden-regular")
    if kind_normalized in {"occluder", "close", "occluder_close_view"}:
        return generate_occluder_sample(seed=seed, scheme_id=scheme_id or "garden-occluder-close")
    if kind_normalized in {"analytic", "acceptance"}:
        return generate_analytic_sample(seed=seed, scheme_id=scheme_id or "acceptance-analytic")
    raise ValueError(f"未知样本规模类型：{kind}")


def write_sample(sample: dict[str, Any], path: str | Path) -> Path:
    return write_json(path, sample)
