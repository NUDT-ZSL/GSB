from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import MaskValidationError
from .image_io import read_array, write_label_png, write_png

CLASS_NAMES: dict[int, str] = {
    0: "lossless",
    1: "blistering",
    2: "peeling",
    3: "hollowing",
}
CLASS_NAMES_ZH: dict[int, str] = {
    0: "无损",
    1: "起甲",
    2: "剥落",
    3: "空鼓",
}
CLASS_COLORS: dict[int, tuple[int, int, int]] = {
    0: (222, 218, 206),
    1: (216, 154, 65),
    2: (186, 74, 63),
    3: (71, 105, 157),
}

TRADITIONAL_PALETTE = np.array(
    [
        [53, 112, 101],
        [43, 91, 126],
        [169, 72, 61],
        [187, 137, 76],
        [213, 207, 188],
        [83, 104, 82],
        [103, 82, 66],
    ],
    dtype=np.float64,
)


@dataclass(frozen=True)
class LayerSet:
    base: np.ndarray
    retouch: np.ndarray
    damage: np.ndarray
    damage_mask: np.ndarray
    category_labels: np.ndarray
    region_truth: dict[str, np.ndarray]

    @property
    def shape(self) -> tuple[int, int]:
        return tuple(self.base.shape[:2])


def _rgb_noise(rng: np.random.Generator, shape: tuple[int, int], amplitude: int) -> np.ndarray:
    return rng.integers(-amplitude, amplitude + 1, size=(*shape, 3), dtype=np.int16)


def _rounded_rgb(values: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(values), 0, 255).astype(np.uint8)


def _distance_from_segment(
    x: np.ndarray,
    y: np.ndarray,
    start: tuple[float, float],
    end: tuple[float, float],
) -> np.ndarray:
    x0, y0 = start
    x1, y1 = end
    dx = x1 - x0
    dy = y1 - y0
    denominator = dx * dx + dy * dy
    projection = ((x - x0) * dx + (y - y0) * dy) / denominator
    projection = np.clip(projection, 0.0, 1.0)
    nearest_x = x0 + projection * dx
    nearest_y = y0 + projection * dy
    return np.sqrt((x - nearest_x) ** 2 + (y - nearest_y) ** 2)


def _make_damage_mask(height: int, width: int) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    y, x = np.mgrid[0:height, 0:width]
    x_norm = (x - (width - 1) / 2.0) / (width / 2.0)
    y_norm = (y - (height - 1) / 2.0) / (height / 2.0)

    peel_angle = np.arctan2(y - height * 0.48, x - width * 0.68)
    peel_radius = 1.0 + 0.16 * np.sin(5.0 * peel_angle) + 0.08 * np.sin(11.0 * peel_angle + 0.8)
    peel_metric = (
        ((x - width * 0.68) / (width * 0.15)) ** 2
        + ((y - height * 0.48) / (height * 0.15)) ** 2
    ) / (peel_radius**2)
    peeling = peel_metric <= 1.0

    hollow_metric = (
        ((x - width * 0.27) / (width * 0.19)) ** 2
        + ((y - height * 0.75) / (height * 0.17)) ** 2
    )
    hollowing = hollow_metric + 0.06 * np.sin(7.0 * x_norm + 2.0 * y_norm) <= 1.0

    blistering = np.zeros((height, width), dtype=bool)
    strokes = (
        ((width * 0.12, height * 0.18), (width * 0.40, height * 0.31), 2.4),
        ((width * 0.57, height * 0.15), (width * 0.90, height * 0.25), 2.1),
        ((width * 0.51, height * 0.68), (width * 0.88, height * 0.78), 2.6),
    )
    for start, end, radius in strokes:
        distance = _distance_from_segment(x.astype(float), y.astype(float), start, end)
        centerline = distance <= radius
        ridge = (distance > radius) & (distance <= radius + 2.8)
        blistering |= centerline | (ridge & (np.sin(x * 0.37 + y * 0.21) > -0.2))

    mask = np.zeros((height, width), dtype=np.uint8)
    hollow_only = hollowing & ~peeling & ~blistering
    peel_only = peeling & ~hollow_only
    blister_only = blistering & ~hollow_only & ~peel_only
    mask[hollow_only] = 3
    mask[peel_only] = 2
    mask[blister_only] = 1
    return mask, {
        "hollowing": hollow_only,
        "peeling": peel_only,
        "blistering": blister_only,
    }


def generate_sample(
    seed: int = 20260517,
    width: int = 160,
    height: int = 112,
) -> LayerSet:
    if width < 32 or height < 24:
        raise ValueError("Sample dimensions must be at least 32x24 pixels.")
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]

    block_height = max(12, int(round(height * 0.25)))
    block_width = max(12, int(round(width * 0.20)))
    gradient_start = min(height - 4, block_height * 3)
    block_rows = np.minimum(y // block_height, 2)
    block_cols = np.minimum(x // block_width, 4)
    block_index = block_rows * 5 + block_cols
    base_block_id = np.full((height, width), -1, dtype=np.int16)
    palette_index = block_index % len(TRADITIONAL_PALETTE)
    block_colors = TRADITIONAL_PALETTE[palette_index]
    top_mask = y < gradient_start
    base = np.zeros((height, width, 3), dtype=np.float64)
    base[top_mask] = block_colors[top_mask]
    base_block_id[top_mask] = block_index[top_mask] + 1

    gradient_t = np.clip((y - gradient_start) / max(1, height - gradient_start - 1), 0.0, 1.0)
    plaster_top = np.array([205.0, 198.0, 181.0])
    plaster_bottom = np.array([145.0, 151.0, 137.0])
    gradient = (
        (1.0 - gradient_t[..., None]) * plaster_top
        + gradient_t[..., None] * plaster_bottom
    )
    gradient[..., 0] += 9.0 * x_norm_like(x)
    gradient[..., 1] += 4.0 * np.sin(x / max(1.0, width - 1) * np.pi * 2.0)
    base[~top_mask] = gradient[~top_mask]

    illumination = 1.0 + 0.035 * np.cos((x / max(1, width - 1) - 0.5) * np.pi)
    base *= illumination[..., None]
    base += _rgb_noise(rng, (height, width), 5)
    base = _rounded_rgb(base)

    brush_alpha = np.zeros((height, width), dtype=np.float64)
    retouch_base = base.astype(np.float64)
    brush_regions: list[dict[str, Any]] = []
    designed_strokes = (
        ((0.05, 0.17), (0.96, 0.22), 5.0, 0.24, np.array([14.0, -6.0, 3.0])),
        ((0.09, 0.39), (0.87, 0.44), 4.6, 0.31, np.array([-6.0, 11.0, -4.0])),
        ((0.18, 0.58), (0.72, 0.61), 4.0, 0.28, np.array([9.0, -3.0, 8.0])),
        ((0.62, 0.08), (0.48, 0.93), 5.5, 0.22, np.array([-8.0, -7.0, 9.0])),
    )
    for start_norm, end_norm, radius, peak_alpha, color_shift in designed_strokes:
        start = (start_norm[0] * (width - 1), start_norm[1] * (height - 1))
        end = (end_norm[0] * (width - 1), end_norm[1] * (height - 1))
        distance = _distance_from_segment(x.astype(float), y.astype(float), start, end)
        wobble = 1.0 + 0.18 * np.sin(x * 0.19 + y * 0.13)
        alpha = peak_alpha * np.exp(-((distance / (radius * wobble)) ** 2))
        alpha *= 0.72 + 0.28 * np.sin((x + 2.0 * y) * 0.21) ** 2
        brush_alpha = np.maximum(brush_alpha, np.clip(alpha, 0.0, 0.62))
        stroke_color = np.clip(base + color_shift + 2.0 * np.sin((x + y) * 0.28)[..., None], 0.0, 255.0)
        retouch_base = retouch_base * (1.0 - alpha[..., None]) + stroke_color * alpha[..., None]
        brush_regions.append(
            {
                "start": [round(start[0], 3), round(start[1], 3)],
                "end": [round(end[0], 3), round(end[1], 3)],
                "radius": radius,
                "peak_alpha": peak_alpha,
            }
        )

    patch_color_shift = np.zeros((height, width, 3), dtype=np.float64)
    patch_color_shift[..., 0] = 11.0 * np.sin(x / width * np.pi * 2.0)
    patch_color_shift[..., 1] = 8.0 * np.cos(y / height * np.pi * 2.5)
    patch_color_shift[..., 2] = -7.0 * np.sin((x + y) / (width + height) * np.pi * 2.0)
    retouch_base += patch_color_shift
    retouch_base += _rgb_noise(rng, (height, width), 4)
    retouch = _rounded_rgb(retouch_base)

    damage_mask, class_masks = _make_damage_mask(height, width)
    damage_image = (
        base.astype(np.float64) * 0.49
        + np.array([74.0, 66.0, 55.0])
        + 16.0 * np.sin(x * 0.14 + y * 0.08)[..., None]
    )
    damage_image[class_masks["hollowing"]] = (
        base[class_masks["hollowing"]] * 0.72
        + np.array([36.0, 39.0, 35.0])
    )
    damage_image[class_masks["peeling"]] = (
        base[class_masks["peeling"]] * 0.22
        + np.array([86.0, 67.0, 53.0])
    )
    damage_image[class_masks["blistering"]] = (
        base[class_masks["blistering"]] * 0.82
        + np.array([48.0, 45.0, 33.0])
    )
    damage_image += _rgb_noise(rng, (height, width), 6)
    damage = _rounded_rgb(damage_image)

    region_truth = {
        "category_id": damage_mask.copy(),
        "lossless": (damage_mask == 0).astype(np.uint8),
        "base_block_id": base_block_id,
        "plaster_gradient_band": (~top_mask).astype(np.uint8),
        "brush_alpha_u8": np.clip(np.rint(brush_alpha * 255.0), 0, 255).astype(np.uint8),
        "class_mask_blistering": class_masks["blistering"].astype(np.uint8),
        "class_mask_peeling": class_masks["peeling"].astype(np.uint8),
        "class_mask_hollowing": class_masks["hollowing"].astype(np.uint8),
    }

    return LayerSet(
        base=base,
        retouch=retouch,
        damage=damage,
        damage_mask=damage_mask,
        category_labels=damage_mask.copy(),
        region_truth=region_truth,
    )


def x_norm_like(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x.astype(np.float64)
    return (x.astype(np.float64) - float(np.min(x))) / max(1.0, float(np.max(x) - np.min(x)))


def validate_layers(
    base: np.ndarray,
    retouch: np.ndarray,
    damage: np.ndarray,
    damage_mask: np.ndarray,
    category_labels: np.ndarray | None = None,
) -> None:
    layers = {
        "base_layer": np.asarray(base),
        "retouch_layer": np.asarray(retouch),
        "damage_layer": np.asarray(damage),
    }
    expected_shape: tuple[int, int] | None = None
    expected_layer = ""
    for layer_name, array in layers.items():
        if array.ndim != 3 or array.shape[2] != 3:
            coordinate = [0, 0] if array.ndim >= 2 else [0]
            raise MaskValidationError(
                f"{layer_name} must be an HxWx3 RGB array.",
                layer=layer_name,
                coordinate=coordinate,
                details={"shape": list(array.shape)},
            )
        if array.dtype.kind not in "ui":
            raise MaskValidationError(
                f"{layer_name} must contain integer RGB values.",
                layer=layer_name,
                coordinate=[0, 0],
                details={"dtype": str(array.dtype)},
            )
        invalid_rgb = np.argwhere((array < 0) | (array > 255))
        if invalid_rgb.size:
            coordinates = [[int(row), int(col), int(channel)] for row, col, channel in invalid_rgb[:32]]
            first = coordinates[0]
            raise MaskValidationError(
                f"{layer_name} RGB values must be in 0..255.",
                layer=layer_name,
                coordinate=first[:2],
                coordinates=[coordinate[:2] for coordinate in coordinates],
                details={
                    "invalid_value": int(array[tuple(first)]),
                    "invalid_channel": first[2],
                    "invalid_pixel_count": int(invalid_rgb.shape[0]),
                },
            )
        if expected_shape is None:
            expected_shape = tuple(array.shape[:2])
            expected_layer = layer_name
        elif tuple(array.shape[:2]) != expected_shape:
            coordinate = (
                [0, min(array.shape[1], expected_shape[1])]
                if array.shape[1] != expected_shape[1]
                else [max(0, min(array.shape[0], expected_shape[0]) - 1), 0]
            )
            raise MaskValidationError(
                f"{layer_name} dimensions do not match {expected_layer}.",
                layer=layer_name,
                coordinate=coordinate,
                details={
                    "expected": list(expected_shape),
                    "actual": list(array.shape[:2]),
                    "reference_layer": expected_layer,
                },
            )

    mask_array = np.asarray(damage_mask)
    if mask_array.ndim != 2:
        raise MaskValidationError(
            "damage_mask must be a two-dimensional mask.",
            layer="damage_mask",
            coordinate=[0, 0],
            details={"shape": list(mask_array.shape)},
        )
    if expected_shape is not None and tuple(mask_array.shape) != expected_shape:
        coordinate = (
            [0, min(mask_array.shape[1], expected_shape[1])]
            if mask_array.shape[1] != expected_shape[1]
            else [max(0, min(mask_array.shape[0], expected_shape[0]) - 1), 0]
        )
        raise MaskValidationError(
            "damage_mask dimensions do not match the RGB layers.",
            layer="damage_mask",
            coordinate=coordinate,
            details={"expected": list(expected_shape), "actual": list(mask_array.shape)},
        )
    if mask_array.dtype.kind not in "ui":
        raise MaskValidationError(
            "damage_mask values must be integer class codes.",
            layer="damage_mask",
            coordinate=[0, 0],
            details={"dtype": str(mask_array.dtype)},
        )
    invalid_coordinates = np.argwhere((mask_array < 0) | (mask_array > 3))
    if invalid_coordinates.size:
        coordinates = [[int(row), int(col)] for row, col in invalid_coordinates[:32]]
        raise MaskValidationError(
            "damage_mask permits only class codes 0, 1, 2 and 3.",
            layer="damage_mask",
            coordinate=coordinates[0],
            coordinates=coordinates,
            details={
                "invalid_value": int(mask_array[tuple(invalid_coordinates[0])]),
                "invalid_pixel_count": int(invalid_coordinates.shape[0]),
            },
        )

    if category_labels is not None:
        label_array = np.asarray(category_labels)
        if label_array.shape != mask_array.shape:
            coordinate = [
                min(label_array.shape[0] if label_array.ndim > 0 else 0, mask_array.shape[0]),
                min(label_array.shape[1] if label_array.ndim > 1 else 0, mask_array.shape[1]),
            ]
            raise MaskValidationError(
                "category_labels dimensions do not match damage_mask.",
                layer="category_labels",
                coordinate=coordinate,
                details={"expected": list(mask_array.shape), "actual": list(label_array.shape)},
            )
        invalid_labels = np.argwhere((label_array < 0) | (label_array > 3))
        if invalid_labels.size:
            coordinates = [[int(row), int(col)] for row, col in invalid_labels[:32]]
            raise MaskValidationError(
                "category_labels permits only class codes 0, 1, 2 and 3.",
                layer="category_labels",
                coordinate=coordinates[0],
                coordinates=coordinates,
            )
        if label_array.dtype.kind not in "ui":
            raise MaskValidationError(
                "category_labels values must be integer class codes.",
                layer="category_labels",
                coordinate=[0, 0],
                details={"dtype": str(label_array.dtype)},
            )
        if not np.array_equal(label_array, mask_array):
            mismatch = np.argwhere(label_array != mask_array)
            coordinates = [[int(row), int(col)] for row, col in mismatch[:32]]
            raise MaskValidationError(
                "category_labels must agree pixel-for-pixel with damage_mask.",
                layer="category_labels",
                coordinate=coordinates[0],
                coordinates=coordinates,
                details={"mismatch_pixel_count": int(mismatch.shape[0])},
            )


def save_sample(sample: LayerSet, out_dir: str | Path, seed: int) -> dict[str, str]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    named_arrays = {
        "base_layer": sample.base,
        "retouch_layer": sample.retouch,
        "damage_layer": sample.damage,
        "damage_mask": sample.damage_mask,
        "category_labels": sample.category_labels,
    }
    for name, array in named_arrays.items():
        npy_path = directory / f"{name}.npy"
        np.save(npy_path, array)
        files[name] = str(npy_path)
        if array.ndim == 3:
            png_path = directory / f"{name}.png"
            write_png(png_path, array)
            files[f"{name}_png"] = str(png_path)
        elif array.ndim == 2:
            png_path = directory / f"{name}.png"
            write_png(png_path, array)
            files[f"{name}_png"] = str(png_path)
    mask_png = directory / "damage_mask_classes.png"
    write_label_png(mask_png, sample.damage_mask, CLASS_COLORS)
    files["damage_mask_classes_png"] = str(mask_png)

    truth_path = directory / "region_truth.npz"
    np.savez_compressed(truth_path, **sample.region_truth)
    files["region_truth"] = str(truth_path)
    metadata_path = directory / "sample_manifest.json"
    import json

    metadata = {
        "seed": int(seed),
        "height": int(sample.shape[0]),
        "width": int(sample.shape[1]),
        "class_names": CLASS_NAMES,
        "class_names_zh": CLASS_NAMES_ZH,
        "files": files,
        "truth_arrays": sorted(sample.region_truth),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    files["sample_manifest"] = str(metadata_path)
    return files


def load_layers(
    base_layer: np.ndarray | str | Path,
    retouch_layer: np.ndarray | str | Path,
    damage_layer: np.ndarray | str | Path,
    damage_mask: np.ndarray | str | Path,
    category_labels: np.ndarray | str | Path | None = None,
    region_truth: dict[str, np.ndarray] | str | Path | None = None,
) -> LayerSet:
    def as_array(value: np.ndarray | str | Path) -> np.ndarray:
        return read_array(value) if isinstance(value, (str, Path)) else np.asarray(value)

    base = as_array(base_layer)
    retouch = as_array(retouch_layer)
    damage = as_array(damage_layer)
    mask = as_array(damage_mask)
    labels = mask.copy() if category_labels is None else as_array(category_labels)
    validate_layers(base, retouch, damage, mask, labels)
    truth: dict[str, np.ndarray] = {}
    if isinstance(region_truth, dict):
        truth = {name: value.copy() for name, value in region_truth.items()}
    elif region_truth is not None:
        source = Path(region_truth)
        with np.load(source, allow_pickle=False) as loaded:
            truth = {name: loaded[name].copy() for name in loaded.files}
    return LayerSet(
        base=base.astype(np.uint8, copy=False),
        retouch=retouch.astype(np.uint8, copy=False),
        damage=damage.astype(np.uint8, copy=False),
        damage_mask=mask.astype(np.uint8, copy=False),
        category_labels=labels.astype(np.uint8, copy=False),
        region_truth=truth,
    )


def load_sample(sample_dir: str | Path) -> LayerSet:
    directory = Path(sample_dir)
    labels_path = directory / "category_labels.npy"
    truth_path = directory / "region_truth.npz"
    return load_layers(
        directory / "base_layer.npy",
        directory / "retouch_layer.npy",
        directory / "damage_layer.npy",
        directory / "damage_mask.npy",
        labels_path if labels_path.exists() else None,
        truth_path if truth_path.exists() else None,
    )
