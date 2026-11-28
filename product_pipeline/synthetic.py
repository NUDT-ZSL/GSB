"""Deterministic product shots with rolling-shutter truth for offline acceptance."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    DEFAULT_FPS,
    DEFAULT_FRAME_COUNT,
    DEFAULT_HEIGHT,
    DEFAULT_SEED,
    DEFAULT_WIDTH,
    PIPELINE_VERSION,
    QUALITY_LIMITS,
    default_paths,
)
from .imaging import bilinear_sample, gray_float, soft_blur, write_png


_FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}


def _draw_text(
    image: np.ndarray,
    text: str,
    x: int,
    y: int,
    scale: int,
    value: float,
) -> None:
    cursor = x
    for char in text:
        bitmap = _FONT.get(char.upper(), _FONT[" "])
        for row, bits in enumerate(bitmap):
            for col, bit in enumerate(bits):
                if bit == "1":
                    yy = y + row * scale
                    xx = cursor + col * scale
                    image[yy : yy + scale, xx : xx + scale] = value
        cursor += (len(bitmap[0]) + 1) * scale


def _add_blob(
    image: np.ndarray,
    cx: float,
    cy: float,
    sigma: float,
    amplitude: float,
) -> None:
    height, width = image.shape
    radius = int(max(2, sigma * 4))
    x0, x1 = max(0, int(cx) - radius), min(width, int(cx) + radius + 1)
    y0, y1 = max(0, int(cy) - radius), min(height, int(cy) + radius + 1)
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    patch = amplitude * np.exp(
        -((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * sigma * sigma)
    )
    image[y0:y1, x0:x1] += patch


def _barcode(
    image: np.ndarray,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    rng: np.random.Generator,
) -> None:
    cursor = x0
    while cursor < x1:
        width = int(rng.integers(1, 4))
        gap = int(rng.integers(1, 4))
        if rng.random() < 0.62:
            image[y0:y1, cursor : min(x1, cursor + width)] = 0.12
        cursor += width + gap


def build_world(
    width: int,
    height: int,
    seed: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Create a static product scene and its nominal layout in world pixels."""

    rng = np.random.default_rng(seed)
    world_w = width + 150
    world_h = height + 125
    yy, xx = np.mgrid[0:world_h, 0:world_w]
    world = (
        0.185
        + 0.035 * yy / max(1, world_h - 1)
        + 0.018 * np.sin(xx / 37.0)
        + rng.normal(0.0, 0.006, (world_h, world_w))
    )

    for _ in range(95):
        cx = rng.uniform(4, world_w - 4)
        cy = rng.uniform(4, world_h - 4)
        sigma = rng.uniform(0.7, 2.6)
        amplitude = rng.choice([-1.0, 1.0]) * rng.uniform(0.03, 0.11)
        _add_blob(world, cx, cy, sigma, amplitude)
    for _ in range(30):
        cx = rng.uniform(4, world_w - 4)
        cy = rng.uniform(4, world_h - 4)
        value = rng.uniform(0.35, 0.58)
        world[max(0, int(cy) - 1) : int(cy) + 2, max(0, int(cx) - 1) : int(cx) + 2] = value

    box_x0 = int(round(width * 0.49))
    box_x1 = box_x0 + int(round(width * 0.60))
    box_y0 = int(round(height * 0.33))
    box_y1 = box_y0 + int(round(height * 0.86))
    box_x1 = min(world_w - 20, box_x1)
    box_y1 = min(world_h - 20, box_y1)

    shadow = np.zeros_like(world)
    _add_blob(shadow, box_x1 + 8, (box_y0 + box_y1) / 2, 12, 0.18)
    _add_blob(shadow, (box_x0 + box_x1) / 2, box_y1 + 8, 16, 0.14)
    world -= shadow

    world[box_y0:box_y1, box_x0:box_x1] = 0.80
    product_texture = rng.normal(0.0, 0.011, (box_y1 - box_y0, box_x1 - box_x0))
    world[box_y0:box_y1, box_x0:box_x1] += product_texture
    world[box_y0 : box_y0 + 3, box_x0:box_x1] = 0.12
    world[box_y1 - 3 : box_y1, box_x0:box_x1] = 0.12
    world[box_y0:box_y1, box_x0 : box_x0 + 3] = 0.09
    world[box_y0:box_y1, box_x1 - 3 : box_x1] = 0.09

    label_x0 = box_x0 + int(round(width * 0.10))
    label_y0 = box_y0 + int(round(height * 0.14))
    label_x1 = min(box_x1 - 14, label_x0 + int(round(width * 0.42)))
    label_y1 = label_y0 + int(round(height * 0.27))
    world[label_y0:label_y1, label_x0:label_x1] = 0.925
    world[label_y0 : label_y0 + 2, label_x0:label_x1] = 0.18
    world[label_y1 - 2 : label_y1, label_x0:label_x1] = 0.18
    world[label_y0:label_y1, label_x0 : label_x0 + 2] = 0.18
    world[label_y0:label_y1, label_x1 - 2 : label_x1] = 0.18

    text_scale = 2 if width >= 220 else 1
    text_y = label_y0 + 8
    _draw_text(world, "EXO-24", label_x0 + 8, text_y, text_scale, 0.08)
    _draw_text(
        world,
        "LOT A7",
        label_x0 + 8,
        text_y + 8 * text_scale,
        max(1, text_scale - 1),
        0.12,
    )
    _draw_text(
        world,
        "GLASS",
        label_x0 + 8,
        text_y + 13 * text_scale,
        max(1, text_scale - 1),
        0.16,
    )

    barcode_y0 = box_y1 - int(round(height * 0.19))
    barcode_y1 = barcode_y0 + int(round(height * 0.10))
    barcode_x0 = box_x0 + int(round(width * 0.12))
    barcode_x1 = box_x1 - int(round(width * 0.12))
    _barcode(world, barcode_x0, barcode_x1, barcode_y0, barcode_y1, rng)

    corner_y = box_y0 + int(round(height * 0.08))
    corner_x = box_x1 - int(round(width * 0.10))
    world[corner_y : corner_y + 9, corner_x : corner_x + 2] = 0.20
    world[corner_y : corner_y + 2, corner_x : corner_x + 9] = 0.20
    world[corner_y + 7 : corner_y + 9, corner_x : corner_x + 9] = 0.20

    world = soft_blur(world, passes=1)
    world = np.clip(world, 0.015, 0.985)
    layout = {
        "world_width": world_w,
        "world_height": world_h,
        "product_box": [box_x0, box_y0, box_x1, box_y1],
        "vertical_edges": [
            [box_x0, box_y0, box_x0, box_y1],
            [box_x1 - 1, box_y0, box_x1 - 1, box_y1],
        ],
        "horizontal_edges": [
            [box_x0, box_y0, box_x1, box_y0],
            [box_x0, box_y1 - 1, box_x1, box_y1 - 1],
        ],
        "label_box": [label_x0, label_y0, label_x1, label_y1],
        "critical_regions": [
            {
                "name": "label_and_logo",
                "rect": [
                    label_x0 - 5,
                    label_y0 - 4,
                    label_x1 + 5,
                    label_y1 + 4,
                ],
            },
            {
                "name": "product_core",
                "rect": [
                    box_x0 + int(round(width * 0.04)),
                    box_y0 + int(round(height * 0.08)),
                    box_x1 - int(round(width * 0.04)),
                    box_y1 - int(round(height * 0.06)),
                ],
            },
        ],
    }
    return world.astype(np.float64), layout


def build_poses(frame_count: int) -> np.ndarray:
    index = np.arange(frame_count, dtype=np.float64)
    x = 35.0 + 0.72 * index + 1.45 * np.sin(0.78 * index) + 0.58 * np.sin(1.91 * index)
    y = 33.0 + 2.10 * np.sin(0.82 * index) + 0.68 * np.sin(0.31 * index)
    return np.column_stack([x, y])


def _velocity_at(poses: np.ndarray, frame: int) -> tuple[float, float]:
    if len(poses) == 1:
        return 0.0, 0.0
    if frame == 0:
        return tuple((poses[1] - poses[0]).tolist())
    if frame == len(poses) - 1:
        return tuple((poses[-1] - poses[-2]).tolist())
    return tuple(((poses[frame + 1] - poses[frame - 1]) / 2.0).tolist())


def _render_ideal(world: np.ndarray, pose: np.ndarray, height: int, width: int) -> np.ndarray:
    yy, xx = np.indices((height, width), dtype=np.float64)
    return bilinear_sample(world, xx + pose[0], yy + pose[1])


def _render_rolling_shutter(
    world: np.ndarray,
    pose: np.ndarray,
    velocity: tuple[float, float],
    readout_seconds: float,
    fps: float,
    height: int,
    width: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    yy, xx = np.indices((height, width), dtype=np.float64)
    row_u = yy[:, 0] / max(1, height - 1)
    # Velocities are expressed in pixels per frame by the pose generator.
    row_dx = velocity[0] * readout_seconds * fps * row_u
    row_dy = velocity[1] * readout_seconds * fps * row_u
    xs = xx + pose[0] + row_dx[:, None]
    ys = yy + pose[1] + row_dy[:, None]
    return bilinear_sample(world, xs, ys), row_dx, row_dy


def generate_fixtures(
    root: Path | str | None = None,
    seed: int = DEFAULT_SEED,
    frame_count: int = DEFAULT_FRAME_COUNT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    fps: float = DEFAULT_FPS,
    readout_seconds: float = 0.021,
    force: bool = False,
) -> dict[str, Any]:
    """Generate deterministic distorted/ideal frames plus physical truth."""

    paths = default_paths(Path(root) if root else None)
    fixtures = paths["fixtures"]
    if fixtures.exists() and any(fixtures.iterdir()) and not force:
        metadata_path = paths["metadata"]
        if metadata_path.exists():
            return json.loads(metadata_path.read_text(encoding="utf-8"))
        raise FileExistsError(f"{fixtures} is non-empty; pass force=True")

    if frame_count < 3 or frame_count > 600:
        raise ValueError("frame_count must be in [3, 600]")
    paths["distorted"].mkdir(parents=True, exist_ok=True)
    paths["ideal"].mkdir(parents=True, exist_ok=True)
    for old in list(paths["distorted"].glob("*.png")) + list(paths["ideal"].glob("*.png")):
        old.unlink()

    world, layout = build_world(width, height, seed)
    poses = build_poses(frame_count)
    frames: list[dict[str, Any]] = []
    pixel_velocities: list[dict[str, float]] = []
    row_u = np.arange(height, dtype=np.float64) / max(1, height - 1)
    for index in range(frame_count):
        velocity = _velocity_at(poses, index)
        distorted, sample_dx, sample_dy = _render_rolling_shutter(
            world,
            poses[index],
            velocity,
            readout_seconds,
            fps,
            height,
            width,
        )
        ideal = _render_ideal(world, poses[index], height, width)
        distorted_path = f"distorted/frame_{index:04d}.png"
        ideal_path = f"ideal/frame_{index:04d}.png"
        write_png(paths["fixtures"] / distorted_path, distorted)
        write_png(paths["fixtures"] / ideal_path, ideal)
        correction_dx = -sample_dx * 0.0 - (sample_dx - sample_dx.mean())
        correction_dy = -(sample_dy - sample_dy.mean())
        pixel_velocities.append(
            {"vx_px_per_frame": velocity[0], "vy_px_per_frame": velocity[1]}
        )
        frames.append(
            {
                "index": index,
                "distorted_file": distorted_path,
                "ideal_file": ideal_path,
                "pose": {
                    "x": float(poses[index, 0]),
                    "y": float(poses[index, 1]),
                    "vx_px_per_frame": float(velocity[0]),
                    "vy_px_per_frame": float(velocity[1]),
                    "row_readout_seconds": float(readout_seconds),
                },
                "pose_relative_to_first": {
                    "x": float(poses[index, 0] - poses[0, 0]),
                    "y": float(poses[index, 1] - poses[0, 1]),
                },
                "rolling_shutter_truth": {
                    "row_u": [float(v) for v in row_u[:: max(1, height // 12)]],
                    "sample_dx_px": [
                        float(v) for v in sample_dx[:: max(1, height // 12)]
                    ],
                    "sample_dy_px": [
                        float(v) for v in sample_dy[:: max(1, height // 12)]
                    ],
                    "correction_dx_px": [
                        float(v) for v in correction_dx[:: max(1, height // 12)]
                    ],
                    "correction_dy_px": [
                        float(v) for v in correction_dy[:: max(1, height // 12)]
                    ],
                },
            }
        )

    metadata = {
        "schema_version": 1,
        "pipeline_version": PIPELINE_VERSION,
        "seed": int(seed),
        "frame_count": int(frame_count),
        "width": int(width),
        "height": int(height),
        "fps": float(fps),
        "readout": {
            "row_readout_seconds": float(readout_seconds),
            "row_time_seconds": float(readout_seconds / max(1, height)),
            "total_readout_seconds": float(readout_seconds),
            "source": "ground_truth",
        },
        "scene": layout,
        "quality_limits": dict(QUALITY_LIMITS),
        "frames": frames,
    }
    metadata_path = paths["metadata"]
    temp_path = metadata_path.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temp_path.replace(metadata_path)
    return metadata


def load_metadata(root: Path | str | None = None) -> dict[str, Any]:
    paths = default_paths(Path(root) if root else None)
    metadata_path = paths["metadata"]
    if not metadata_path.exists():
        raise FileNotFoundError(
            f"{metadata_path} is missing; run `python -m product_pipeline generate` first"
        )
    return json.loads(metadata_path.read_text(encoding="utf-8"))


def clear_fixtures(root: Path | str | None = None) -> None:
    paths = default_paths(Path(root) if root else None)
    if paths["fixtures"].exists():
        shutil.rmtree(paths["fixtures"])
    paths["fixtures"].mkdir(parents=True, exist_ok=True)
