from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class SyntheticDataset:
    frames: np.ndarray
    timestamps: np.ndarray
    truth: dict[str, Any]
    fps: float
    seed: int


_PALETTES: tuple[dict[str, tuple[int, int, int]], ...] = (
    {
        "sky": (177, 207, 232),
        "ground": (81, 118, 72),
        "road": (92, 96, 101),
        "line": (244, 242, 225),
        "accent": (191, 148, 100),
    },
    {
        "sky": (38, 29, 26),
        "ground": (55, 45, 39),
        "road": (67, 58, 52),
        "line": (231, 220, 188),
        "accent": (232, 132, 45),
    },
    {
        "sky": (115, 78, 128),
        "ground": (68, 57, 75),
        "road": (76, 72, 84),
        "line": (239, 205, 78),
        "accent": (181, 130, 155),
    },
    {
        "sky": (91, 121, 119),
        "ground": (62, 76, 74),
        "road": (67, 78, 79),
        "line": (211, 236, 212),
        "accent": (156, 224, 204),
    },
    {
        "sky": (13, 18, 35),
        "ground": (29, 36, 48),
        "road": (42, 47, 57),
        "line": (226, 237, 255),
        "accent": (214, 70, 70),
    },
)


def _make_scene(height: int, width: int, shot: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + 1009 * (shot + 1))
    palette = _PALETTES[shot % len(_PALETTES)]
    yy, xx = np.mgrid[0:height, 0:width]
    horizon = int(height * 0.32)

    sky = np.asarray(palette["sky"], dtype=np.float64)
    ground = np.asarray(palette["ground"], dtype=np.float64)
    road = np.asarray(palette["road"], dtype=np.float64)
    line = np.asarray(palette["line"], dtype=np.float64)
    accent = np.asarray(palette["accent"], dtype=np.float64)

    image = np.empty((height, width, 3), dtype=np.float64)
    vertical = (yy / max(1, height - 1))[..., None]
    image[:] = sky * (1.0 - 0.30 * vertical) + ground * (0.30 * vertical)
    image[horizon:] = (
        ground * (1.0 - 0.42 * vertical[horizon:])
        + road * (0.42 * vertical[horizon:])
    )

    row = np.arange(height, dtype=np.float64)[:, None]
    rel = np.clip((row - horizon) / max(1, height - horizon - 1), 0.0, 1.0)
    center = width * 0.5 + width * 0.035 * np.sin(rel * np.pi * 0.82)
    half_width = width * (0.055 + 0.52 * rel)
    road_mask = (yy >= horizon) & (np.abs(xx - center) <= half_width)
    rel_map = np.broadcast_to(rel, (height, width))
    image[road_mask] = (
        road * (0.86 + 0.14 * rel_map[road_mask, None])
        + np.array([4.0, 3.0, 2.0]) * (1.0 - rel_map[road_mask, None])
    )

    road_noise = rng.normal(0.0, 4.3, size=(height, width, 1))
    image[road_mask] += road_noise[road_mask]

    for lane_offset in (-0.31, 0.31):
        lane_x = center + half_width * lane_offset
        line_width = np.maximum(1, np.rint(1.1 + 2.0 * rel)).astype(int)
        lane_mask = (
            (yy >= horizon)
            & (np.abs(xx - lane_x) <= line_width)
        )
        dash = ((np.floor((yy - horizon) / 5.0).astype(int) % 4) < 3)
        lane_mask &= dash
        image[lane_mask] = line

    center_dash = (
        (yy >= horizon)
        & (np.abs(xx - center) <= (1 + 2 * rel))
        & ((np.floor((yy - horizon) / 4.0).astype(int) % 3) == 0)
    )
    image[center_dash] = line * 0.96

    for side in (-1.0, 1.0):
        side_x = width * 0.5 + side * width * (0.40 + 0.07 * np.sin(rel * 5.0))
        side_mask = (
            (yy > horizon)
            & (np.abs(xx - side_x) <= (1.5 + 2.5 * rel))
        )
        image[side_mask] = accent

    for _ in range(18):
        cx = int(rng.integers(2, width - 2))
        cy = int(rng.integers(horizon + 2, height - 2))
        bw = int(rng.integers(2, 7))
        bh = int(rng.integers(2, 6))
        color = accent if rng.random() < 0.55 else line
        image[cy : cy + bh, cx : cx + bw] = (
            0.58 * color + 0.42 * image[cy : cy + bh, cx : cx + bw]
        )

    for _ in range(10):
        bx = int(rng.integers(3, width - 10))
        by = int(rng.integers(1, horizon - 3))
        bw = int(rng.integers(2, 9))
        bh = int(rng.integers(2, 6))
        image[by : by + bh, bx : bx + bw] = accent * 0.76 + 28.0

    vignette = 1.0 - 0.12 * (
        ((xx - width / 2) / (width / 2)) ** 2
        + ((yy - height / 2) / (height / 2)) ** 2
    )
    image *= vignette[..., None]
    return np.clip(image, 0.0, 255.0)


def _shuffle_blocks(image: np.ndarray, seed: int, block: int = 12) -> np.ndarray:
    """Rearrange complete pixel blocks without changing the image histogram."""

    height, width, channels = image.shape
    rows = height // block
    cols = width // block
    cropped = image[: rows * block, : cols * block]
    blocks = cropped.reshape(rows, block, cols, block, channels).transpose(0, 2, 1, 3, 4)
    flat = blocks.reshape(rows * cols, block, block, channels).copy()
    rng = np.random.default_rng(seed)
    order = rng.permutation(rows * cols)
    shuffled = flat[order].reshape(rows, cols, block, block, channels)
    result = shuffled.transpose(0, 2, 1, 3, 4).reshape(rows * block, cols * block, channels)
    if result.shape != image.shape:
        padded = image.copy()
        padded[: result.shape[0], : result.shape[1]] = result
        return padded
    return result


def _smoothstep_derivative(length: int) -> np.ndarray:
    u = (np.arange(length, dtype=np.float64) + 0.5) / length
    weights = 6.0 * u * (1.0 - u)
    return weights / weights.sum()


def _render(
    scenes: list[np.ndarray],
    x_field: np.ndarray,
    y_field: np.ndarray,
    tint: np.ndarray,
    blur: float,
    frame_seed: int,
) -> np.ndarray:
    height, width = x_field.shape
    scene = scenes[0]
    rng = np.random.default_rng(frame_seed)

    def sample(offset_x: float, offset_y: float, target: np.ndarray) -> np.ndarray:
        sx = np.mod(x_field + offset_x, width)
        sy = np.mod(y_field + offset_y, height)
        x0 = np.floor(sx).astype(np.int64)
        y0 = np.floor(sy).astype(np.int64)
        x1 = (x0 + 1) % width
        y1 = (y0 + 1) % height
        wx = (sx - x0)[..., None]
        wy = (sy - y0)[..., None]
        top = target[y0, x0] * (1.0 - wx) + target[y0, x1] * wx
        bottom = target[y1, x0] * (1.0 - wx) + target[y1, x1] * wx
        return top * (1.0 - wy) + bottom * wy

    sampled = sample(0.0, 0.0, scene)
    if blur > 0.35:
        offsets = (-blur, 0.0, blur)
        accum = np.zeros_like(sampled)
        for offset in offsets:
            accum += sample(offset * 0.55, offset * 0.18, scene)
        sampled = accum / len(offsets)

    sampled *= tint[..., None]
    sampled += rng.normal(0.0, 1.7, size=sampled.shape)
    return np.clip(sampled, 0.0, 255.0).astype(np.uint8)


def generate_dataset(
    seed: int = 42,
    n_frames: int = 360,
    height: int = 96,
    width: int = 120,
    fps: float = 30.0,
) -> SyntheticDataset:
    """Create a deterministic synthetic driver-training recording.

    The sample deliberately contains hard cuts, a timestamp-only gap, a
    same-histogram motion reversal, motion blur, illumination drift, and a
    short tail segment suitable for merging.
    """

    if n_frames < 320:
        raise ValueError("n_frames must be at least 320 for the built-in scenario")
    if height % 12 or width % 12:
        raise ValueError("height and width must be divisible by 12")

    rng = np.random.default_rng(seed)
    true_boundaries = [60, 126, 214, 292]
    true_shots = [0, *true_boundaries, n_frames]
    events = [
        {"start_frame": 18, "end_frame": 44, "label": "start"},
        {"start_frame": 70, "end_frame": 118, "label": "turn"},
        {"start_frame": 186, "end_frame": 237, "label": "lane_change"},
        {"start_frame": 248, "end_frame": 282, "label": "stop"},
    ]

    scenes = [_make_scene(height, width, shot, seed) for shot in range(5)]
    shuffled_tail = _shuffle_blocks(scenes[4], seed + 7717)

    speed = np.zeros(n_frames, dtype=np.float64)
    start_ramp = np.linspace(0.06, 1.75, 27)
    speed[18:45] = start_ramp
    speed[45:248] = 1.75 + 0.05 * np.sin(np.arange(45, 248) / 9.0)
    speed[248:283] = np.linspace(1.75, 0.0, 35)
    speed[283:] = 0.0

    yaw_rate = np.zeros(n_frames, dtype=np.float64)
    turn_u = (np.arange(70, 119, dtype=np.float64) - 69.5) / 49.0
    yaw_rate[70:119] = 0.0170 * np.sin(np.pi * turn_u) ** 2

    lane_delta = np.zeros(n_frames, dtype=np.float64)
    lane_delta[186:238] = 32.0 * _smoothstep_derivative(52)

    pan_delta = np.zeros(n_frames, dtype=np.float64)
    pan_delta[310:320] = 0.95
    pan_delta[320:330] = -0.95

    shake_x = rng.normal(0.0, 0.055, size=n_frames)
    shake_y = rng.normal(0.0, 0.040, size=n_frames)
    shake_x += 0.045 * np.sin(np.arange(n_frames) / 2.7)
    shake_y += 0.035 * np.sin(np.arange(n_frames) / 3.4 + 0.6)
    shake_x[314:328] *= 0.20
    shake_y[314:328] *= 0.20

    forward = np.cumsum(speed)
    lateral = np.cumsum(lane_delta)
    yaw = np.cumsum(yaw_rate)
    pan = np.cumsum(pan_delta)

    gap_jump = np.zeros(n_frames, dtype=np.float64)
    gap_jump[100:] = 12.0
    lateral += gap_jump

    frames = np.empty((n_frames, height, width, 3), dtype=np.uint8)
    yy, xx = np.mgrid[0:height, 0:width]
    horizon = height * 0.32

    for index in range(n_frames):
        shot = int(np.searchsorted(true_boundaries, index, side="right"))
        scene = scenes[shot]
        if 320 <= index < 352:
            scene = shuffled_tail

        shear = yaw[index] * (yy - horizon)
        x_field = xx + lateral[index] + pan[index] + shear + shake_x[index]
        y_field = yy + forward[index] + shake_y[index]

        tint = np.ones((height, width), dtype=np.float64)
        if shot == 1:
            rel = np.clip((index - 60) / 66.0, 0.0, 1.0)
            tint *= 1.18 - 0.48 * rel
        if shot == 3:
            rel = np.clip((index - 214) / 78.0, 0.0, 1.0)
            tint *= 1.10 - 0.25 * rel
        if 334 <= index < 338:
            tint *= 1.0 + 0.12 * (index - 333)
        tint *= 1.0 + 0.018 * np.sin(index / 4.5)

        motion_amount = (
            abs(speed[index] - (speed[index - 1] if index else 0.0))
            + abs(lane_delta[index])
            + 90.0 * abs(yaw_rate[index])
        )
        blur = float(np.clip(motion_amount * 0.45, 0.0, 1.8))
        frame = _render(
            [scene],
            x_field,
            y_field,
            tint,
            blur,
            seed + 104729 * (index + 1),
        )

        if index == 353:
            noise = rng.normal(0.0, 24.0, size=frame.shape)
            frame = np.clip(frame.astype(np.float64) + noise, 0.0, 255.0).astype(np.uint8)
        elif index >= 352:
            noise = rng.normal(0.0, 11.0, size=frame.shape)
            frame = np.clip(frame.astype(np.float64) * 0.94 + noise, 0.0, 255.0).astype(np.uint8)

        frames[index] = frame

    timestamps = np.arange(n_frames, dtype=np.float64) / fps
    timestamps += rng.normal(0.0, 0.0012, size=n_frames)
    timestamps[100:] += 0.20
    timestamps = np.maximum.accumulate(timestamps)

    truth: dict[str, Any] = {
        "seed": seed,
        "fps": fps,
        "frame_count": n_frames,
        "frame_shape": [height, width, 3],
        "true_boundaries": true_boundaries,
        "true_shots": [
            {"shot_id": idx, "start_frame": start, "end_frame": end - 1}
            for idx, (start, end) in enumerate(zip(true_shots[:-1], true_shots[1:]))
        ],
        "true_events": events,
        "known_non_cut_anomalies": [
            {
                "kind": "timestamp_gap_with_continuous_motion",
                "frame": 100,
                "timestamp_gap_s": 0.20,
            },
            {
                "kind": "motion_direction_flip_same_histogram",
                "frame": 320,
            },
            {
                "kind": "short_tail_noise_segment",
                "frame": 352,
            },
        ],
    }
    return SyntheticDataset(
        frames=frames,
        timestamps=timestamps,
        truth=truth,
        fps=fps,
        seed=seed,
    )
