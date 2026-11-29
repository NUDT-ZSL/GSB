"""Deterministic synthetic conservation-scan generator."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .color import srgb_to_lab
from .imageops import (
    clip01,
    dilate_binary,
    from_uint8,
    gaussian_blur,
    gradient_magnitude,
    luminance,
    to_uint8,
)
from .io_utils import (
    cleanup_directory,
    commit_atomic_directory,
    prepare_atomic_directory,
    sha256_file,
    write_json,
)


SCHEMA_VERSION = "1.0"
PATCH_COUNT = 12


def _round_list(values: np.ndarray, digits: int = 8) -> list[float]:
    return [round(float(value), digits) for value in np.asarray(values).reshape(-1)]


def _save_png(path: Path, array: np.ndarray, *, mode: str = "RGB") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "L":
        image = Image.fromarray(np.asarray(array, dtype=np.uint8), mode="L")
    else:
        source = np.asarray(array)
        image_array = source if source.dtype == np.uint8 else to_uint8(source)
        image = Image.fromarray(image_array, mode="RGB")
    image.save(path, format="PNG", compress_level=6, optimize=False)


def _save_mask(path: Path, mask: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.where(mask, 255, 0).astype(np.uint8), mode="L").save(
        path, format="PNG", compress_level=6, optimize=False
    )


def _cubic_bezier(
    rng: np.random.Generator,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
) -> list[tuple[int, int]]:
    points = np.array(
        [
            [rng.uniform(x0, x1), rng.uniform(y0, y1)],
            [rng.uniform(x0, x1), rng.uniform(y0, y1)],
            [rng.uniform(x0, x1), rng.uniform(y0, y1)],
            [rng.uniform(x0, x1), rng.uniform(y0, y1)],
        ],
        dtype=np.float64,
    )
    t = np.linspace(0.0, 1.0, 48, dtype=np.float64)[:, None]
    curve = (
        ((1.0 - t) ** 3) * points[0]
        + 3.0 * ((1.0 - t) ** 2) * t * points[1]
        + 3.0 * (1.0 - t) * (t**2) * points[2]
        + (t**3) * points[3]
    )
    return [(int(round(x)), int(round(y))) for x, y in curve]


def _idealize(raw: np.ndarray, coefficients: np.ndarray) -> np.ndarray:
    raw = np.asarray(raw, dtype=np.float64)
    result = np.empty_like(raw)
    for channel in range(3):
        intercept, linear, quadratic = coefficients[channel]
        result[..., channel] = intercept + linear * raw[..., channel] + quadratic * raw[..., channel] ** 2
    return clip01(result)


def _make_card_values(rng: np.random.Generator) -> tuple[np.ndarray, list[str]]:
    paper_anchors = np.array(
        [
            [0.84, 0.75, 0.62],
            [0.78, 0.70, 0.57],
            [0.72, 0.64, 0.52],
            [0.88, 0.80, 0.68],
            [0.68, 0.60, 0.48],
            [0.76, 0.67, 0.54],
        ],
        dtype=np.float64,
    )
    ink_anchors = np.array(
        [
            [0.15, 0.14, 0.13],
            [0.68, 0.18, 0.16],
            [0.14, 0.20, 0.44],
            [0.33, 0.48, 0.24],
            [0.54, 0.42, 0.18],
            [0.29, 0.24, 0.34],
        ],
        dtype=np.float64,
    )
    values = np.vstack([paper_anchors, ink_anchors])
    values += rng.normal(0.0, 0.008, size=values.shape)
    values = np.clip(values, 0.03, 0.95)
    roles = ["paper"] * 6 + ["ink"] * 6
    return values, roles


def _draw_artwork(
    raw: np.ndarray,
    detail_mask: np.ndarray,
    rng: np.random.Generator,
    card_bbox: tuple[int, int, int, int],
) -> np.ndarray:
    height, width = detail_mask.shape
    image = Image.fromarray(to_uint8(raw), mode="RGB")
    mask_image = Image.fromarray(np.zeros((height, width), dtype=np.uint8), mode="L")
    draw = ImageDraw.Draw(image)
    mask_draw = ImageDraw.Draw(mask_image)
    art_top = card_bbox[1] + card_bbox[3] + 12

    ink_colors = [
        (35, 31, 28),
        (42, 37, 34),
        (28, 33, 46),
        (72, 52, 35),
        (106, 31, 28),
    ]
    for _ in range(9):
        points = _cubic_bezier(rng, 20, width - 20, art_top, height - 18)
        stroke_width = int(rng.integers(2, 6))
        color = ink_colors[int(rng.integers(0, len(ink_colors)))]
        draw.line(points, fill=color, width=stroke_width, joint="curve")
        mask_draw.line(points, fill=255, width=stroke_width + 2, joint="curve")

    fibre_colors = [(186, 164, 132), (205, 184, 151), (166, 143, 116)]
    for _ in range(30):
        x0 = int(rng.integers(8, width - 8))
        y0 = int(rng.integers(art_top, height - 8))
        length = int(rng.integers(5, 27))
        angle = float(rng.uniform(-0.38, 0.38))
        x1 = int(np.clip(x0 + math.cos(angle) * length, 2, width - 3))
        y1 = int(np.clip(y0 + math.sin(angle) * length, art_top, height - 3))
        color = fibre_colors[int(rng.integers(0, len(fibre_colors)))]
        draw.line((x0, y0, x1, y1), fill=color, width=1)
        mask_draw.line((x0, y0, x1, y1), fill=255, width=1)

    seal_size = int(rng.integers(42, 64))
    seal_x = int(width - seal_size - int(rng.integers(16, 35)))
    seal_y = int(height - seal_size - int(rng.integers(16, 34)))
    seal_red = (155, 40, 35)
    if rng.random() < 0.5:
        draw.rectangle(
            (seal_x, seal_y, seal_x + seal_size, seal_y + seal_size),
            outline=seal_red,
            width=3,
        )
        mask_draw.rectangle(
            (seal_x, seal_y, seal_x + seal_size, seal_y + seal_size),
            outline=255,
            width=4,
        )
    else:
        draw.ellipse(
            (seal_x, seal_y, seal_x + seal_size, seal_y + seal_size),
            outline=seal_red,
            width=3,
        )
        mask_draw.ellipse(
            (seal_x, seal_y, seal_x + seal_size, seal_y + seal_size),
            outline=255,
            width=4,
        )
    for row in range(2):
        for column in range(2):
            cx = seal_x + seal_size * (0.34 + 0.32 * column)
            cy = seal_y + seal_size * (0.34 + 0.32 * row)
            half = int(seal_size * 0.12)
            draw.line((cx - half, cy, cx + half, cy), fill=seal_red, width=2)
            draw.line((cx, cy - half, cx, cy + half), fill=seal_red, width=2)
            mask_draw.line((cx - half, cy, cx + half, cy), fill=255, width=3)
            mask_draw.line((cx, cy - half, cx, cy + half), fill=255, width=3)

    detail_mask[:, :] = np.asarray(mask_image, dtype=np.uint8) > 0
    return from_uint8(np.asarray(image, dtype=np.uint8))


def _draw_color_card(
    raw: np.ndarray,
    measured: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, tuple[int, int, int, int], list[tuple[int, int, int, int]]]:
    height, width = raw.shape[:2]
    patch_w, patch_h, gap = 24, 22, 4
    card_x, card_y = 16, 16
    card_w = 6 * patch_w + 5 * gap + 12
    card_h = 2 * patch_h + gap + 12
    if card_x + card_w >= width - 4 or card_y + card_h >= height - 4:
        raise ValueError("image is too small for the synthetic color card")
    image = Image.fromarray(to_uint8(raw), mode="RGB")
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        (card_x, card_y, card_x + card_w, card_y + card_h),
        fill=(194, 190, 180),
        outline=(48, 48, 46),
        width=1,
    )
    bboxes: list[tuple[int, int, int, int]] = []
    for index, value in enumerate(measured):
        row, column = divmod(index, 6)
        x = card_x + 6 + column * (patch_w + gap)
        y = card_y + 6 + row * (patch_h + gap)
        color = tuple(int(round(float(channel) * 255.0)) for channel in value)
        draw.rectangle((x, y, x + patch_w - 1, y + patch_h - 1), fill=color)
        bboxes.append((x, y, patch_w, patch_h))
    return from_uint8(np.asarray(image, dtype=np.uint8)), (
        card_x,
        card_y,
        card_w,
        card_h,
    ), bboxes


def _apply_sensor_response(
    clean_raw: np.ndarray,
    rng: np.random.Generator,
    *,
    blur_sigma: float,
    defocus_sigma: float,
    defocus_amount: float,
    noise_sigma: float,
) -> np.ndarray:
    height, width = clean_raw.shape[:2]
    base = gaussian_blur(clean_raw, blur_sigma)
    extra = gaussian_blur(clean_raw, defocus_sigma)
    yy, xx = np.mgrid[0:height, 0:width]
    cx = rng.uniform(0.25, 0.78) * width
    cy = rng.uniform(0.30, 0.82) * height
    radius = rng.uniform(0.14, 0.24) * min(width, height)
    field = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * radius * radius))
    blurred = base * (1.0 - defocus_amount * field[..., None]) + extra * (
        defocus_amount * field[..., None]
    )
    noise = rng.normal(0.0, noise_sigma, size=blurred.shape)
    fixed_pattern = rng.normal(0.0, noise_sigma * 0.22, size=(1, width, 3))
    return clip01(blurred + noise + fixed_pattern)


def generate_item(
    item_index: int,
    *,
    seed: int,
    width: int,
    height: int,
) -> dict[str, Any]:
    item_number = item_index + 1
    item_id = f"artifact_{item_number:03d}"
    item_seed = int(seed) + item_index * 104729
    rng = np.random.default_rng(item_seed)
    height = int(height + 12 * (item_index % 2))
    width = int(width + 16 * (item_index % 3))

    paper = np.array([0.78, 0.70, 0.58]) + rng.normal(0.0, 0.025, size=3)
    yy, xx = np.mgrid[0:height, 0:width]
    xn = xx / max(1, width - 1)
    yn = yy / max(1, height - 1)
    illumination = (
        1.0
        + 0.055 * np.sin(2.0 * np.pi * (1.15 * xn + 0.18 * yn) + rng.uniform(0, 2 * np.pi))
        + 0.035 * np.cos(2.0 * np.pi * (0.25 * xn - 1.4 * yn) + rng.uniform(0, 2 * np.pi))
        - 0.045 * ((xn - 0.52) ** 2 + (yn - 0.48) ** 2)
    )
    raw = paper[None, None, :] * illumination[..., None]
    raw += rng.normal(0.0, 0.0035, size=raw.shape)
    raw = clip01(raw)
    detail_mask = np.zeros((height, width), dtype=bool)

    card_x, card_y, card_w, card_h = 16, 16, 176, 60
    measured, roles = _make_card_values(rng)
    raw_with_art = _draw_artwork(raw.copy(), detail_mask, rng, (card_x, card_y, card_w, card_h))

    correction_coefficients = np.array(
        [
            [0.012, 0.58 + rng.uniform(-0.012, 0.012), 0.20 + rng.uniform(-0.008, 0.008)],
            [0.014, 0.66 + rng.uniform(-0.012, 0.012), 0.18 + rng.uniform(-0.008, 0.008)],
            [0.010, 0.78 + rng.uniform(-0.012, 0.012), 0.14 + rng.uniform(-0.008, 0.008)],
        ],
        dtype=np.float64,
    )
    reference_art = _idealize(raw_with_art, correction_coefficients)
    raw_with_card, card_bbox, patch_bboxes = _draw_color_card(raw_with_art, measured, rng)

    scan = _apply_sensor_response(
        raw_with_card,
        rng,
        blur_sigma=float(rng.uniform(0.42, 0.62)),
        defocus_sigma=float(rng.uniform(0.9, 1.2)),
        defocus_amount=float(rng.uniform(0.22, 0.38)),
        noise_sigma=float(rng.uniform(0.010, 0.016)),
    )
    scan_uint8 = to_uint8(scan)

    card_inner = np.zeros((height, width), dtype=bool)
    for x, y, patch_width, patch_height in patch_bboxes:
        card_inner[y : y + patch_height, x : x + patch_width] = True
    detail_mask[card_inner] = False
    paper_region = ~dilate_binary(detail_mask, 2)
    paper_region[: card_bbox[1] + card_bbox[3] + 10, :] = False
    paper_region[:4, :] = False
    paper_region[-4:, :] = False
    paper_region[:, :4] = False
    paper_region[:, -4:] = False
    edge_threshold = max(
        0.035,
        float(np.percentile(gradient_magnitude(luminance(reference_art))[detail_mask], 55.0))
        if np.any(detail_mask)
        else 0.035,
    )
    edge_mask = detail_mask & (
        gradient_magnitude(luminance(reference_art)) >= edge_threshold
    )

    reference_rgb = _idealize(measured, correction_coefficients)
    reference_lab = srgb_to_lab(reference_rgb)
    patches: list[dict[str, Any]] = []
    for index, bbox in enumerate(patch_bboxes):
        patches.append(
            {
                "id": f"P{index + 1:02d}",
                "role": roles[index],
                "bbox": [int(value) for value in bbox],
                "measured_reflectance_rgb": _round_list(measured[index]),
                "reference_srgb": _round_list(reference_rgb[index]),
                "reference_lab": _round_list(reference_lab[index]),
            }
        )

    directory = item_id
    scan_path = Path(directory) / "scan.png"
    reference_path = Path(directory) / "reference.png"
    detail_path = Path(directory) / "detail_mask.png"
    edge_path = Path(directory) / "edge_mask.png"
    paper_path = Path(directory) / "paper_region_mask.png"
    card_path = Path(directory) / "color_card.json"
    card_payload = {
        "schema_version": SCHEMA_VERSION,
        "item_id": item_id,
        "image": {"width": width, "height": height},
        "patch_count": len(patches),
        "expected_patch_count": PATCH_COUNT,
        "card_bbox": [int(value) for value in card_bbox],
        "patches": patches,
    }
    return {
        "id": item_id,
        "directory": directory,
        "width": width,
        "height": height,
        "seed": item_seed,
        "scan_path": scan_path,
        "reference_path": reference_path,
        "detail_path": detail_path,
        "edge_path": edge_path,
        "paper_path": paper_path,
        "card_path": card_path,
        "scan_uint8": scan_uint8,
        "reference": reference_art,
        "detail_mask": detail_mask,
        "edge_mask": edge_mask,
        "paper_mask": paper_region,
        "card_payload": card_payload,
        "patch_bboxes": patch_bboxes,
    }


def generate_dataset(
    output_dir: Path,
    *,
    seed: int = 20261130,
    count: int = 4,
    width: int = 480,
    height: int = 360,
    force: bool = False,
) -> dict[str, Any]:
    if count < 1:
        raise ValueError("count must be at least 1")
    if width < 240 or height < 220:
        raise ValueError("generated images must be at least 240x220")
    output_dir = Path(output_dir)
    staging = prepare_atomic_directory(output_dir, force)
    try:
        item_records: list[dict[str, Any]] = []
        for index in range(count):
            generated = generate_item(index, seed=seed, width=width, height=height)
            item_dir = staging / generated["directory"]
            item_dir.mkdir(parents=True, exist_ok=True)
            _save_png(staging / generated["scan_path"], generated["scan_uint8"], mode="RGB")
            _save_png(staging / generated["reference_path"], generated["reference"], mode="RGB")
            _save_mask(staging / generated["detail_path"], generated["detail_mask"])
            _save_mask(staging / generated["edge_path"], generated["edge_mask"])
            _save_mask(staging / generated["paper_path"], generated["paper_mask"])
            write_json(staging / generated["card_path"], generated["card_payload"])
            item_records.append(
                {
                    "id": generated["id"],
                    "directory": generated["directory"],
                    "seed": generated["seed"],
                    "width": generated["width"],
                    "height": generated["height"],
                    "files": {
                        "scan": generated["scan_path"].as_posix(),
                        "reference": generated["reference_path"].as_posix(),
                        "color_card": generated["card_path"].as_posix(),
                        "detail_mask": generated["detail_path"].as_posix(),
                        "edge_mask": generated["edge_path"].as_posix(),
                        "paper_region_mask": generated["paper_path"].as_posix(),
                    },
                    "sha256": {
                        "scan": sha256_file(staging / generated["scan_path"]),
                        "color_card": sha256_file(staging / generated["card_path"]),
                        "detail_mask": sha256_file(staging / generated["detail_path"]),
                    },
                }
            )
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "generator": {
                "name": "deterministic-synthetic-conservation-scanner",
                "version": "1.0",
                "seed": int(seed),
                "base_size": [int(width), int(height)],
            },
            "expected_patch_count": PATCH_COUNT,
            "items": item_records,
        }
        write_json(staging / "manifest.json", manifest)
        commit_atomic_directory(staging, output_dir)
        return manifest
    except Exception:
        cleanup_directory(staging)
        raise

