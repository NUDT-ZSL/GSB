from __future__ import annotations

import math
from typing import Any

import numpy as np

from .sample import Sample, validate_sample


DEFAULT_BLOCK_WIDTHS = (144, 136, 152, 144, 152)
DEFAULT_OVERLAP = 20
DEFAULT_HEIGHT = 128

_GAIN_ENDPOINTS = (
    (0.80, 0.88),
    (1.14, 1.02),
    (0.91, 0.97),
    (1.18, 1.06),
    (0.86, 0.94),
)
_GAMMA_ENDPOINTS = (
    (1.45, 1.25),
    (0.70, 0.80),
    (1.35, 1.15),
    (0.66, 0.78),
    (1.20, 1.44),
)


def _curve_samples(
    start: float,
    end: float,
    *,
    bump_at: float | None = None,
    bump_width: float = 0.10,
    bump_amplitude: float = 0.0,
    sample_count: int = 33,
) -> tuple[np.ndarray, np.ndarray]:
    positions = np.linspace(0.0, 1.0, sample_count)
    values = start + (end - start) * positions
    if bump_at is not None:
        values = values + bump_amplitude * np.exp(
            -0.5 * ((positions - bump_at) / bump_width) ** 2
        )
    return positions, values


def _make_latent_texture(rng: np.random.Generator, height: int, width: int) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    field = np.full((height, width), 116.0, dtype=np.float64)
    field += 5.0 * np.sin(2.0 * np.pi * xx / 97.0 + 0.7)
    field += 3.5 * np.sin(2.0 * np.pi * yy / 41.0 + 1.9)
    field += 2.5 * np.sin(2.0 * np.pi * (xx * 0.7 + yy * 1.3) / 29.0)
    field += rng.normal(0.0, 8.5, size=(height, width))

    speckle_count = max(20, (height * width) // 5000)
    for _ in range(speckle_count):
        x = int(rng.integers(2, width - 2))
        y = int(rng.integers(2, height - 2))
        radius = int(rng.integers(1, 3))
        delta = float(rng.uniform(-24.0, 20.0))
        _paint_disk(field, x, y, radius, float(field[y, x] + delta))
    return np.clip(field, 12.0, 242.0)


def _paint_disk(
    field: np.ndarray,
    center_x: int,
    center_y: int,
    radius: int,
    value: float | None = None,
    offset: float | None = None,
) -> None:
    height, width = field.shape
    x0 = max(0, center_x - radius)
    x1 = min(width, center_x + radius + 1)
    y0 = max(0, center_y - radius)
    y1 = min(height, center_y + radius + 1)
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    inside = (xx - center_x) ** 2 + (yy - center_y) ** 2 <= radius * radius
    patch = field[y0:y1, x0:x1]
    if value is not None:
        patch[inside] = value
    elif offset is not None:
        patch[inside] = patch[inside] + offset


def _draw_damage_polyline(
    field: np.ndarray,
    annotation: np.ndarray,
    points: list[tuple[float, float]],
    *,
    radius: int,
    darkness: int,
) -> None:
    height, width = field.shape
    for start, end in zip(points[:-1], points[1:]):
        x0, y0 = start
        x1, y1 = end
        distance = max(abs(x1 - x0), abs(y1 - y0))
        steps = max(1, int(math.ceil(distance * 2.0)))
        for step in range(steps + 1):
            fraction = step / steps
            x = int(round(x0 + (x1 - x0) * fraction))
            y = int(round(y0 + (y1 - y0) * fraction))
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if dx * dx + dy * dy > radius * radius:
                        continue
                    px = x + dx
                    py = y + dy
                    if 0 <= px < width and 0 <= py < height:
                        annotation[py, px] = True
                        core = abs(dx) + abs(dy) <= 1
                        value = darkness if core else darkness + 22
                        field[py, px] = min(float(field[py, px]), float(value))


def _bbox_from_mask(mask: np.ndarray) -> list[int]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return [0, 0, 0, 0]
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def _add_repeat_region(
    field: np.ndarray,
    regions: list[dict[str, Any]],
    *,
    region_id: str,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    echo_shift: int,
) -> None:
    patch = field[y0:y1, x0:x1].copy()
    echoed = np.roll(patch, echo_shift, axis=1)
    field[y0:y1, x0:x1] = 0.62 * patch + 0.38 * echoed
    regions.append(
        {
            "region_id": region_id,
            "bbox": [int(x0), int(y0), int(x1), int(y1)],
            "method": "mixed_echo",
            "echo_shift": int(echo_shift),
        }
    )


def _build_damage(
    field: np.ndarray,
    specs: list[dict[str, Any]],
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    height, width = field.shape
    annotation = np.zeros((height, width), dtype=bool)
    regions: list[dict[str, Any]] = []
    for spec in specs:
        before = annotation.copy()
        for polyline in spec["polylines"]:
            _draw_damage_polyline(
                field,
                annotation,
                polyline,
                radius=int(spec.get("radius", 1)),
                darkness=int(spec.get("darkness", 30)),
            )
        added = annotation & ~before
        regions.append(
            {
                "region_id": spec["region_id"],
                "type": spec["type"],
                "bbox": _bbox_from_mask(added),
                "area": int(added.sum()),
                "points": [
                    [int(round(point[0])), int(round(point[1]))]
                    for polyline in spec["polylines"]
                    for point in polyline
                ],
            }
        )
    return annotation, regions


def generate_sample(
    seed: int,
    *,
    height: int = DEFAULT_HEIGHT,
    block_widths: tuple[int, ...] = DEFAULT_BLOCK_WIDTHS,
    overlap: int = DEFAULT_OVERLAP,
) -> Sample:
    if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
        raise ValueError("seed must be an integer")
    if height < 64:
        raise ValueError("height must be at least 64")
    if overlap < 8:
        raise ValueError("overlap must be at least 8")
    if len(block_widths) < 2 or any(int(width) <= overlap for width in block_widths):
        raise ValueError("each block width must exceed overlap")

    seed = int(seed)
    rng_seed = seed if seed >= 0 else seed & ((1 << 64) - 1)
    rng = np.random.default_rng(rng_seed)
    height = int(height)
    overlap = int(overlap)
    widths = [int(value) for value in block_widths]
    total_width = sum(widths)
    margin = overlap + 12
    vertical_margin = 8

    latent = _make_latent_texture(rng, height, total_width)
    repeats: list[dict[str, Any]] = []

    block_starts = np.cumsum([0] + widths).astype(int).tolist()
    _add_repeat_region(
        latent,
        repeats,
        region_id="R01",
        x0=block_starts[1] + 94,
        x1=block_starts[1] + 132,
        y0=18,
        y1=height - 18,
        echo_shift=11,
    )
    _add_repeat_region(
        latent,
        repeats,
        region_id="R02",
        x0=block_starts[2] + 101,
        x1=block_starts[2] + 140,
        y0=16,
        y1=height - 16,
        echo_shift=9,
    )
    _add_repeat_region(
        latent,
        repeats,
        region_id="R03",
        x0=block_starts[3] + 70,
        x1=block_starts[3] + 126,
        y0=20,
        y1=height - 20,
        echo_shift=13,
    )

    seam_positions = block_starts[1:-1]
    damage_specs: list[dict[str, Any]] = [
        {
            "region_id": "D01",
            "type": "longitudinal_crack",
            "radius": 1,
            "darkness": 28,
            "polylines": [
                [(72, 12), (77, 34), (71, 62), (79, 89), (74, 118)],
            ],
        },
        {
            "region_id": "D02",
            "type": "transverse_crack",
            "radius": 2,
            "darkness": 24,
            "polylines": [
                [(seam_positions[0] - 17, 74), (seam_positions[0] - 7, 69),
                 (seam_positions[0], 73), (seam_positions[0] + 9, 67),
                 (seam_positions[0] + 18, 72)],
            ],
        },
        {
            "region_id": "D03",
            "type": "longitudinal_crack",
            "radius": 1,
            "darkness": 31,
            "polylines": [
                [(214, 17), (219, 44), (213, 71), (220, 99), (216, 121)],
            ],
        },
        {
            "region_id": "D04",
            "type": "alligator_crack",
            "radius": 1,
            "darkness": 33,
            "polylines": [
                [(329, 45), (344, 51), (358, 46), (372, 53)],
                [(331, 58), (345, 63), (360, 57), (375, 65)],
                [(332, 72), (346, 68), (362, 76), (374, 71)],
                [(334, 84), (348, 79), (361, 87), (373, 82)],
            ],
        },
        {
            "region_id": "D05",
            "type": "longitudinal_crack",
            "radius": 1,
            "darkness": 27,
            "polylines": [
                [(463, 15), (469, 48), (464, 79), (471, 112)],
            ],
        },
        {
            "region_id": "D06",
            "type": "transverse_crack",
            "radius": 2,
            "darkness": 22,
            "polylines": [
                [(seam_positions[3] - 18, 51), (seam_positions[3] - 8, 57),
                 (seam_positions[3], 54), (seam_positions[3] + 10, 60),
                 (seam_positions[3] + 19, 55)],
            ],
        },
        {
            "region_id": "D07",
            "type": "edge_crack",
            "radius": 1,
            "darkness": 36,
            "polylines": [
                [(seam_positions[2] - 9, 101), (seam_positions[2], 95),
                 (seam_positions[2] + 10, 102)],
            ],
        },
    ]
    damage_mask, damage_regions = _build_damage(latent, damage_specs)

    block_shifts = [(0, 0), (2, -2), (-1, 1), (-3, -2), (1, 2)]
    if len(block_shifts) < len(widths):
        block_shifts.extend([(0, 0)] * (len(widths) - len(block_shifts)))

    curve_positions = np.linspace(0.0, 1.0, 33)
    gain_curves: list[np.ndarray] = []
    gamma_curves: list[np.ndarray] = []
    for index in range(len(widths)):
        gain_start, gain_end = _GAIN_ENDPOINTS[index % len(_GAIN_ENDPOINTS)]
        gamma_start, gamma_end = _GAMMA_ENDPOINTS[index % len(_GAMMA_ENDPOINTS)]
        if index == 2:
            _, gain_values = _curve_samples(
                gain_start,
                gain_end,
                bump_at=0.88,
                bump_width=0.075,
                bump_amplitude=0.17,
            )
        else:
            _, gain_values = _curve_samples(gain_start, gain_end)
        _, gamma_values = _curve_samples(gamma_start, gamma_end)
        gain_curves.append(gain_values)
        gamma_curves.append(gamma_values)

    padded = np.pad(
        latent,
        ((vertical_margin, vertical_margin), (margin, margin)),
        mode="reflect",
    )
    blocks: list[dict[str, Any]] = []
    raw_blocks: list[np.ndarray] = []
    for index, width in enumerate(widths):
        x_start = block_starts[index]
        x_end = block_starts[index + 1]
        dx, dy = block_shifts[index]
        global_columns = np.arange(x_start - overlap, x_end + overlap)
        source_columns = global_columns - dx + margin
        source_rows = np.arange(height) - dy + vertical_margin
        sampled = padded[np.ix_(source_rows, source_columns)]
        position = np.clip((global_columns - x_start) / max(1, width - 1), 0.0, 1.0)
        gain = np.interp(position, curve_positions, gain_curves[index])
        gamma = np.interp(position, curve_positions, gamma_curves[index])
        normalized = np.clip(sampled / 255.0, 0.0, 1.0)
        exposed = gain[None, :] * np.power(normalized, gamma[None, :]) * 255.0
        exposed += rng.normal(0.0, 1.9, size=exposed.shape)
        raw = np.clip(np.rint(exposed), 0, 255).astype(np.uint8)
        raw_blocks.append(raw)
        blocks.append(
            {
                "block_id": index,
                "segment_id": f"S{index + 1:02d}",
                "x_start": int(x_start),
                "x_end": int(x_end),
                "width": int(width),
                "overlap": int(overlap),
                "true_dx": int(dx),
                "true_dy": int(dy),
                "gain_curve": [float(value) for value in gain_curves[index]],
                "gamma_curve": [float(value) for value in gamma_curves[index]],
                "gain_curve_positions": [float(value) for value in curve_positions],
                "injected_gain_mean": float(np.mean(gain_curves[index])),
                "injected_gamma_mean": float(np.mean(gamma_curves[index])),
                "repeat_region_ids": [
                    region["region_id"]
                    for region in repeats
                    if int(region["bbox"][0]) >= x_start and int(region["bbox"][2]) <= x_end
                ],
            }
        )

    seams: list[dict[str, Any]] = []
    for index in range(len(blocks) - 1):
        left = blocks[index]
        right = blocks[index + 1]
        seams.append(
            {
                "seam_id": index,
                "x": int(left["x_end"]),
                "left_block_id": index,
                "right_block_id": index + 1,
                "left_segment": left["segment_id"],
                "right_segment": right["segment_id"],
                "segment_id": right["segment_id"],
                "overlap": int(overlap),
                "true_dx": int(right["true_dx"] - left["true_dx"]),
                "true_dy": int(right["true_dy"] - left["true_dy"]),
            }
        )

    valid_pixels = [
        raw[:, overlap : overlap + int(block["width"])]
        for raw, block in zip(raw_blocks, blocks)
    ]
    target_median = float(np.median(np.concatenate([part.ravel() for part in valid_pixels])))
    sample = Sample(
        seed=seed,
        height=height,
        width=total_width,
        overlap=overlap,
        blocks=blocks,
        seams=seams,
        raw_blocks=raw_blocks,
        damage_mask=damage_mask,
        damage_regions=damage_regions,
        repeat_regions=repeats,
        target_median=target_median,
        metadata={
            "generator": "pavement-sequence-v1",
            "block_widths": widths,
            "damage_specs": damage_specs,
            "overlap": overlap,
            "note": "All registrations and annotations are generated from the integer seed.",
        },
    )
    validate_sample(sample)
    return sample
