from __future__ import annotations

import colorsys
import hashlib
from collections.abc import Callable
from typing import Any

import numpy as np

from .schema import LATENT_DIM

GROUND_COLORS = {
    "rock": np.array([132.0, 126.0, 116.0]),
    "soil": np.array([119.0, 86.0, 55.0]),
    "grass": np.array([91.0, 139.0, 67.0]),
}
SURFACE_ORDER = ["rock", "soil", "grass", "plant"]


def stable_species_color(species: str) -> np.ndarray:
    digest = hashlib.sha256(species.encode("utf-8")).digest()
    value = int.from_bytes(digest[:4], "little")
    hue = (70 + value % 90) / 360.0
    saturation = 0.38 + ((value >> 8) % 28) / 100.0
    lightness = 0.34 + ((value >> 16) % 28) / 100.0
    rgb = colorsys.hls_to_rgb(hue, lightness, saturation)
    return np.asarray([channel * 255.0 for channel in rgb], dtype=np.float64)


def build_species_palette(sample: dict[str, Any], species_order: list[str]) -> dict[str, np.ndarray]:
    palette: dict[str, np.ndarray] = {}
    catalog = sample.get("species_catalog") or []
    if isinstance(catalog, list):
        for item in catalog:
            if not isinstance(item, dict):
                continue
            species = str(item.get("species", ""))
            color = item.get("base_color", item.get("color"))
            if species and color is not None:
                palette[species] = np.asarray(color, dtype=np.float64)
    for entry in sample["vegetation"]:
        color = entry.get("base_color")
        if color is not None:
            palette[str(entry["species"])] = np.asarray(color, dtype=np.float64)
    for species in species_order:
        palette.setdefault(species, stable_species_color(species))
    return palette


def surface_mix(record: dict[str, Any]) -> dict[str, float]:
    density = float(record["vegetation_density"])
    slope = float(np.clip(record["slope_norm"], 0.0, 1.0))
    raw = np.array(
        [
            0.06 + 0.30 * slope,
            0.10 + 0.20 * (1.0 - density) + 0.08 * slope,
            0.16 + 0.42 * (1.0 - density),
            0.10 + 0.90 * density,
        ],
        dtype=np.float64,
    )
    mixed = raw / raw.sum()
    return {name: float(value) for name, value in zip(SURFACE_ORDER, mixed)}


def condition_lighting(record: dict[str, Any]) -> float:
    sun = np.asarray(record["sun_component"], dtype=np.float64)
    aspect = np.asarray(record["aspect_component"], dtype=np.float64)
    alignment = float(np.clip(float(np.dot(aspect, sun)), -1.0, 1.0))
    lighting = 0.86 + 0.14 * float(record["sun_intensity"]) + 0.05 * float(record["slope_norm"]) * alignment
    return float(np.clip(lighting, 0.70, 1.20))


def species_color_from_record(
    record: dict[str, Any],
    palette: dict[str, np.ndarray],
    species_order: list[str],
) -> np.ndarray:
    weights = np.asarray([float(record["species_weights"].get(species, 0.0)) for species in species_order], dtype=np.float64)
    total = float(weights.sum())
    if total > 1e-12:
        normalized = weights / total
        color = np.zeros(3, dtype=np.float64)
        for index, species in enumerate(species_order):
            color += normalized[index] * palette[species]
        return color
    if species_order:
        return palette[species_order[0]].copy()
    return GROUND_COLORS["grass"].copy()


def block_base_color(
    record: dict[str, Any],
    palette: dict[str, np.ndarray],
    species_order: list[str],
) -> np.ndarray:
    mix = surface_mix(record)
    plant_color = species_color_from_record(record, palette, species_order)
    return (
        mix["rock"] * GROUND_COLORS["rock"]
        + mix["soil"] * GROUND_COLORS["soil"]
        + mix["grass"] * GROUND_COLORS["grass"]
        + mix["plant"] * plant_color
    )


def preview_color_mean(
    latent: np.ndarray,
    record: dict[str, Any],
    palette: dict[str, np.ndarray],
    species_order: list[str],
) -> np.ndarray:
    base = block_base_color(record, palette, species_order)
    lighting = condition_lighting(record)
    shift = 14.0 * np.tanh(np.asarray(latent, dtype=np.float64)[:3])
    return np.clip(base * lighting + shift, 0.0, 255.0)


def pixel_grain(block_index: int, tile_size: int) -> np.ndarray:
    yy, xx = np.mgrid[0:tile_size, 0:tile_size].astype(np.uint32)
    block_term = np.uint32((int(block_index) * 1442695041) & 0xFFFFFFFF)
    hashed = xx * np.uint32(374761393) + yy * np.uint32(668265263) + block_term
    hashed = (hashed ^ (hashed >> np.uint32(13))) * np.uint32(1274126177)
    hashed = hashed ^ (hashed >> np.uint32(16))
    return hashed.astype(np.float64) / 4294967295.0 * 2.0 - 1.0


def decode_block(
    block_index: int,
    record: dict[str, Any],
    latent: np.ndarray,
    palette: dict[str, np.ndarray],
    species_order: list[str],
    tile_size: int,
    texture_style: str = "procedural",
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    latent_array = np.asarray(latent, dtype=np.float64)
    if texture_style == "analytic":
        species_color = species_color_from_record(record, palette, species_order)
        color = np.clip(np.rint(species_color * condition_lighting(record)), 0, 255).astype(np.uint8)
        rgb = np.full((tile_size, tile_size, 3), color[None, None, :], dtype=np.uint8)
        density = np.full((tile_size, tile_size), float(record["vegetation_density"]), dtype=np.float32)
        color_mean = color.astype(np.float64)
    else:
        base = block_base_color(record, palette, species_order)
        lighting = condition_lighting(record)
        coordinates = (np.arange(tile_size, dtype=np.float64) + 0.5) / tile_size
        u_grid, v_grid = np.meshgrid(coordinates, coordinates)
        wave_large = 0.5 + 0.5 * np.sin(
            2.0 * np.pi * (2.2 * u_grid + 1.7 * v_grid)
            + float(latent_array[0]) * 2.0 * np.pi
            + block_index * 0.071
        )
        wave_fine = 0.5 + 0.5 * np.sin(
            2.0 * np.pi * (5.1 * u_grid - 3.3 * v_grid) + float(latent_array[1]) * 3.0
        )
        grain = pixel_grain(block_index, tile_size)
        field = 0.62 * (2.0 * wave_large - 1.0) + 0.25 * (2.0 * wave_fine - 1.0) + 0.18 * grain
        color_float = base[None, None, :] * lighting
        color_float = color_float + 16.0 * np.tanh(latent_array[:3])[None, None, :]
        color_float = color_float + field[..., None] * np.asarray([18.0, 24.0, 16.0])
        rgb = np.clip(np.rint(color_float), 0, 255).astype(np.uint8)
        density_pattern = 0.05 * (2.0 * wave_large - 1.0) + 0.035 * grain + 0.02 * np.tanh(latent_array[3])
        density = np.clip(float(record["vegetation_density"]) + density_pattern, 0.0, 1.0).astype(np.float32)
        color_mean = rgb.reshape(-1, 3).mean(axis=0)

    meta = {
        "block_id": record["block_id"],
        "block_index": int(block_index),
        "block_row": record["block_row"],
        "block_col": record["block_col"],
        "tile_size": int(tile_size),
        "param_range": record["param_range"],
        "source_entries": record["source_entries"],
        "surface_mix": surface_mix(record),
        "species_weights": record["species_weights"],
        "color_mean_rgb": [float(value) for value in color_mean],
        "density_mean": float(density.mean()),
        "decode_style": texture_style,
        "palette": {species: [float(value) for value in palette[species]] for species in species_order},
    }
    return rgb, density, meta


def decode_atlas(
    condition_set: dict[str, Any],
    latents: np.ndarray,
    sample: dict[str, Any],
    palette: dict[str, np.ndarray] | None = None,
    species_order: list[str] | None = None,
    block_indices: list[int] | np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], dict[str, np.ndarray], list[str]]:
    order = species_order or condition_set["species_order"]
    color_palette = palette or build_species_palette(sample, order)
    tile_size = int(sample["tile_size"])
    block_rows, block_cols = map(int, condition_set["block_grid"])
    atlas_rgb = np.zeros((block_rows * tile_size, block_cols * tile_size, 3), dtype=np.uint8)
    density_atlas = np.zeros((block_rows * tile_size, block_cols * tile_size), dtype=np.float32)
    if block_indices is None:
        indices = list(range(condition_set["block_count"]))
    else:
        indices = [int(value) for value in block_indices]
    metas: list[dict[str, Any]] = []
    for index in indices:
        record = condition_set["records"][index]
        rgb, density, meta = decode_block(
            index,
            record,
            latents[index],
            color_palette,
            order,
            tile_size,
            texture_style=str(sample.get("texture_style", "procedural")),
        )
        row = index // block_cols
        col = index % block_cols
        y0, x0 = row * tile_size, col * tile_size
        atlas_rgb[y0 : y0 + tile_size, x0 : x0 + tile_size, :] = rgb
        density_atlas[y0 : y0 + tile_size, x0 : x0 + tile_size] = density
        metas.append(meta)
    return atlas_rgb, density_atlas, metas, color_palette, order


def decode_selected_blocks(
    condition_set: dict[str, Any],
    latents: np.ndarray,
    sample: dict[str, Any],
    block_indices: list[int],
    palette: dict[str, np.ndarray] | None = None,
    species_order: list[str] | None = None,
) -> dict[int, tuple[np.ndarray, np.ndarray, dict[str, Any]]]:
    order = species_order or condition_set["species_order"]
    color_palette = palette or build_species_palette(sample, order)
    tile_size = int(sample["tile_size"])
    result: dict[int, tuple[np.ndarray, np.ndarray, dict[str, Any]]] = {}
    for index in [int(value) for value in block_indices]:
        result[index] = decode_block(
            index,
            condition_set["records"][index],
            latents[index],
            color_palette,
            order,
            tile_size,
            texture_style=str(sample.get("texture_style", "procedural")),
        )
    return result


def default_color_fn(
    palette: dict[str, np.ndarray],
    species_order: list[str],
) -> Callable[[np.ndarray, dict[str, Any]], np.ndarray]:
    def color_fn(latent: np.ndarray, record: dict[str, Any]) -> np.ndarray:
        return preview_color_mean(latent, record, palette, species_order)

    return color_fn
