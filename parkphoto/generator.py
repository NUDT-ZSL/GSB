"""Deterministic synthetic attraction-capture generator.

The generator intentionally uses only NumPy, Pillow and fixed-seed PRNGs.  No
wall-clock value, host name, locale or process hash is used, so the same seed
and invocation parameters produce byte-identical datasets.
"""

from __future__ import annotations

import math
import zlib
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageDraw

from .constants import (
    DEFAULT_HEIGHT,
    DEFAULT_SEED,
    DEFAULT_SUPERSAMPLE,
    DEFAULT_WIDTH,
    GROUP_ORDER,
    GROUP_TIME_RANGES,
    SCHEMA_DATASET,
)
from .imageio import (
    ensure_dir,
    sha256_file,
    truth_fingerprint,
    write_alpha,
    write_json,
    write_npy,
    write_rgb,
    write_mask,
)


def _normalise_groups(groups: Iterable[str] | None) -> list[str]:
    if groups is None:
        return list(GROUP_ORDER)
    requested = list(dict.fromkeys(str(group).strip().lower() for group in groups))
    requested = [group for group in requested if group]
    if not requested:
        raise ValueError("at least one image group is required")
    known = {group: index for index, group in enumerate(GROUP_ORDER)}
    return sorted(requested, key=lambda group: (known.get(group, 999), group))


def _group_code(group: str) -> int:
    return zlib.crc32(group.encode("utf-8")) & 0x7FFFFFFF


def _image_rng(seed: int, group: str, index: int) -> np.random.Generator:
    sequence = np.random.SeedSequence(
        [int(seed) & 0xFFFFFFFF, _group_code(group), int(index), 0x50484F54]
    )
    return np.random.default_rng(sequence)


def _theme_rng(seed: int, variant: int) -> np.random.Generator:
    sequence = np.random.SeedSequence(
        [int(seed) & 0xFFFFFFFF, int(variant), 0x5448454D]
    )
    return np.random.default_rng(sequence)


def _downsample_float(array: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    source = np.asarray(array, dtype=np.float32)
    if source.ndim == 2:
        image = Image.fromarray(source, mode="F")
        resized = image.resize(size, resample=Image.Resampling.LANCZOS)
        return np.asarray(resized, dtype=np.float32)
    channels = []
    for channel in range(source.shape[2]):
        image = Image.fromarray(np.ascontiguousarray(source[..., channel]), mode="F")
        channels.append(
            np.asarray(
                image.resize(size, resample=Image.Resampling.LANCZOS),
                dtype=np.float32,
            )
        )
    return np.stack(channels, axis=-1)


def _downsample_mask(array: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    image = Image.fromarray((np.clip(array, 0.0, 1.0) * 255).astype(np.uint8))
    resized = image.resize(size, resample=Image.Resampling.LANCZOS)
    return np.asarray(resized, dtype=np.float32) / 255.0


def _smooth_random_field(
    rng: np.random.Generator,
    height: int,
    width: int,
    cell: int = 20,
) -> np.ndarray:
    low_h = max(2, int(math.ceil(height / cell)) + 1)
    low_w = max(2, int(math.ceil(width / cell)) + 1)
    coarse = rng.normal(0.0, 1.0, size=(low_h, low_w)).astype(np.float32)
    image = Image.fromarray(coarse, mode="F").resize(
        (width, height), resample=Image.Resampling.BICUBIC
    )
    field = np.asarray(image, dtype=np.float32)
    spread = float(field.std())
    if spread > 1e-6:
        field = (field - float(field.mean())) / spread
    return np.clip(field * 0.22, -0.6, 0.6)


def _bilinear_sample(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    x = np.clip(x, 0.0, width - 1.0)
    y = np.clip(y, 0.0, height - 1.0)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    wx = (x - x0)[..., None] if image.ndim == 3 else x - x0
    wy = (y - y0)[..., None] if image.ndim == 3 else y - y0
    top = image[y0, x0] * (1.0 - wx) + image[y0, x1] * wx
    bottom = image[y1, x0] * (1.0 - wx) + image[y1, x1] * wx
    return top * (1.0 - wy) + bottom * wy


def _ellipse_mask(
    height: int, width: int, cx: float, cy: float, rx: float, ry: float
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    return ((xx - cx) / max(rx, 1e-6)) ** 2 + ((yy - cy) / max(ry, 1e-6)) ** 2 <= 1.0


def _make_background(seed: int, variant: int, width: int, height: int) -> np.ndarray:
    rng = _theme_rng(seed, variant)
    yy, xx = np.mgrid[0:height, 0:width]
    x = xx.astype(np.float32) / max(width - 1, 1)
    y = yy.astype(np.float32) / max(height - 1, 1)

    palettes = [
        ((16, 32, 68), (42, 91, 136), (252, 148, 90)),
        ((24, 20, 58), (89, 55, 133), (255, 176, 112)),
        ((11, 45, 70), (35, 138, 153), (255, 207, 130)),
        ((38, 18, 64), (139, 54, 100), (255, 208, 126)),
    ]
    top, middle, horizon = palettes[variant % len(palettes)]
    top = np.asarray(top, dtype=np.float32)
    middle = np.asarray(middle, dtype=np.float32)
    horizon = np.asarray(horizon, dtype=np.float32)

    sky_t = np.clip(y / 0.68, 0.0, 1.0)[..., None]
    rgb = top[None, None, :] * (1.0 - sky_t) + middle[None, None, :] * sky_t
    glow = np.clip((1.0 - np.abs(x - 0.76) * 2.3) * (1.0 - y * 0.85), 0.0, 1.0)
    rgb += glow[..., None] * horizon[None, None, :] * 0.28

    water_start = int(height * 0.63)
    water_h = height - water_start
    vy = np.linspace(0.0, 1.0, water_h, dtype=np.float32)[:, None]
    vx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    water = (
        np.asarray([12.0, 35.0, 70.0], dtype=np.float32)[None, None, :]
        + vx[..., None] * np.asarray([5.0, 20.0, 30.0], dtype=np.float32)
        + np.sin(vx * 24.0 + vy * 4.0)[..., None]
        * np.asarray([7.0, 13.0, 18.0], dtype=np.float32)
    )
    rgb[water_start:] = water * (1.0 - vy[..., None] * 0.12)
    rgb = np.clip(rgb, 0.0, 255.0).astype(np.uint8)

    layer = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(layer, "RGBA")

    # Distant trees / silhouettes.
    for _ in range(11):
        cx = int(rng.uniform(-20, width + 20))
        base_y = int(height * rng.uniform(0.51, 0.64))
        tree_h = int(height * rng.uniform(0.08, 0.22))
        color = tuple(int(channel) for channel in rng.integers(15, 50, size=3))
        pts = [
            (cx, base_y - tree_h),
            (cx - tree_h // 3, base_y),
            (cx + tree_h // 3, base_y),
        ]
        draw.polygon(pts, fill=color + (210,))

    # A modest fantasy castle on the horizon.
    castle_x = int(width * rng.uniform(0.33, 0.67))
    castle_y = int(height * 0.54)
    castle_w = int(width * rng.uniform(0.16, 0.23))
    castle_h = int(height * rng.uniform(0.11, 0.17))
    wall = (42, 52, 76, 235)
    draw.rectangle(
        [castle_x - castle_w // 2, castle_y, castle_x + castle_w // 2, castle_y + castle_h],
        fill=wall,
    )
    for offset in (-castle_w // 2, 0, castle_w // 2):
        tower_w = max(8, castle_w // 6)
        draw.rectangle(
            [
                castle_x + offset - tower_w // 2,
                castle_y - castle_h // 2,
                castle_x + offset + tower_w // 2,
                castle_y + castle_h,
            ],
            fill=wall,
        )
        draw.polygon(
            [
                (castle_x + offset - tower_w // 2 - 3, castle_y - castle_h // 2),
                (castle_x + offset, castle_y - castle_h // 2 - tower_w - 7),
                (castle_x + offset + tower_w // 2 + 3, castle_y - castle_h // 2),
            ],
            fill=(30, 34, 58, 245),
        )
    for _ in range(8):
        wx = int(rng.uniform(castle_x - castle_w * 0.4, castle_x + castle_w * 0.4))
        wy = int(rng.uniform(castle_y + 5, castle_y + castle_h * 0.7))
        draw.rectangle([wx, wy, wx + 2, wy + 3], fill=(255, 215, 128, 220))

    # Ferris wheel, drawn as a repeated geometric motif.
    wheel_cx = int(width * 0.16)
    wheel_cy = int(height * 0.43)
    wheel_r = int(height * 0.14)
    draw.ellipse(
        [wheel_cx - wheel_r, wheel_cy - wheel_r, wheel_cx + wheel_r, wheel_cy + wheel_r],
        outline=(74, 117, 146, 150),
        width=2,
    )
    for spoke in range(12):
        angle = spoke * math.tau / 12.0
        ex = wheel_cx + int(math.cos(angle) * wheel_r)
        ey = wheel_cy + int(math.sin(angle) * wheel_r)
        draw.line([wheel_cx, wheel_cy, ex, ey], fill=(64, 103, 132, 120), width=1)

    # Music-note style park lights.
    for _ in range(28):
        lx = int(rng.uniform(0, width))
        ly = int(rng.uniform(int(height * 0.10), int(height * 0.58)))
        radius = int(rng.integers(1, 4))
        tint = tuple(int(channel) for channel in rng.integers(130, 255, size=3))
        draw.ellipse([lx - radius, ly - radius, lx + radius, ly + radius], fill=tint + (150,))

    return np.asarray(layer, dtype=np.uint8)


def _draw_railing(
    rng: np.random.Generator, width: int, height: int
) -> np.ndarray:
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    rail_y = int(height * rng.uniform(0.70, 0.76))
    rail_color = (89, 103, 118, 190)
    dark = (34, 43, 55, 210)
    draw.rectangle([0, rail_y, width, rail_y + 7], fill=rail_color)
    draw.rectangle([0, rail_y + 34, width, rail_y + 40], fill=rail_color)
    post_step = max(54, width // 8)
    for px in range(0, width + post_step, post_step):
        draw.rectangle([px, rail_y - 1, px + 5, height], fill=dark)
        draw.ellipse([px - 4, rail_y - 4, px + 9, rail_y + 7], fill=(123, 138, 151, 220))
    return np.asarray(layer, dtype=np.uint8)


def _render_subject(
    rng: np.random.Generator, width: int, height: int, supersample: int
) -> dict[str, np.ndarray | tuple[int, int]]:
    scale = width / 512.0
    hi_w = width * supersample
    hi_h = height * supersample
    s = float(supersample)

    cx = 256.0 * scale + float(rng.uniform(-18.0, 18.0)) * scale
    head_cy = 116.0 * scale + float(rng.uniform(-5.0, 7.0)) * scale
    head_rx = 34.0 * scale + float(rng.uniform(-2.0, 3.0)) * scale
    head_ry = 43.0 * scale + float(rng.uniform(-2.0, 3.0)) * scale

    body = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    hair = Image.new("L", (hi_w, hi_h), 0)
    splash = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(body)
    hdraw = ImageDraw.Draw(hair)
    sdraw = ImageDraw.Draw(splash)

    def sc(value: float) -> float:
        return value * scale * s

    hx = cx * s
    hy = head_cy * s
    h_rx = head_rx * s
    h_ry = head_ry * s

    # Hair volume and deliberately irregular silhouette.
    hair_points = []
    for index in range(30):
        angle = math.tau * index / 30.0
        radius = 1.0 + 0.10 * math.sin(angle * 5.0 + rng.uniform(-0.3, 0.3))
        hair_points.append(
            (
                hx + math.cos(angle) * h_rx * 1.30 * radius,
                hy - h_ry * 0.05 + math.sin(angle) * h_ry * 1.13 * radius,
            )
        )
    bdraw.polygon(hair_points, fill=(60, 36, 29, 255))
    hdraw.polygon(hair_points, fill=255)

    # Fine wind-blown hair strands.
    strand_count = int(rng.integers(20, 31))
    for index in range(strand_count):
        side = -1.0 if index % 2 == 0 else 1.0
        root_angle = rng.uniform(-2.75, -0.38)
        root = (
            hx + math.cos(root_angle) * h_rx * 0.86,
            hy + math.sin(root_angle) * h_ry * 0.82,
        )
        length = rng.uniform(0.22, 0.72) * h_rx
        bend = rng.uniform(-0.25, 0.25) * h_ry
        end = (
            root[0] + side * length,
            root[1] + rng.uniform(-0.25, 0.15) * length,
        )
        mid = ((root[0] + end[0]) * 0.5, (root[1] + end[1]) * 0.5 + bend)
        width_px = max(1, int(round(rng.choice([1, 1, 1, 2]) * s)))
        bdraw.line([root, mid, end], fill=(62, 38, 29, 255), width=width_px)
        hdraw.line([root, mid, end], fill=255, width=width_px)

    # Neck, torso, and a few folds.
    neck = [
        (hx - sc(12), hy + sc(28)),
        (hx + sc(12), hy + sc(28)),
        (hx + sc(15), hy + sc(55)),
        (hx - sc(15), hy + sc(55)),
    ]
    bdraw.polygon(neck, fill=(188, 111, 93, 255))
    torso = [
        (hx - sc(54), hy + sc(43)),
        (hx + sc(54), hy + sc(43)),
        (hx + sc(67), hy + sc(90)),
        (hx + sc(62), sc(height + 8)),
        (hx - sc(62), sc(height + 8)),
        (hx - sc(67), hy + sc(90)),
    ]
    bdraw.polygon(torso, fill=(207, 45, 54, 255))
    bdraw.rectangle(
        [hx - sc(66), hy + sc(75), hx + sc(65), hy + sc(79)],
        fill=(159, 31, 42, 255),
    )
    bdraw.line(
        [(hx, hy + sc(77)), (hx, sc(height + 2))],
        fill=(153, 28, 39, 255),
        width=max(1, int(round(2.0 * s))),
    )
    # Arms.
    bdraw.polygon(
        [
            (hx - sc(54), hy + sc(48)),
            (hx - sc(79), hy + sc(102)),
            (hx - sc(68), hy + sc(118)),
            (hx - sc(45), hy + sc(64)),
        ],
        fill=(190, 38, 48, 255),
    )

    # Head and face.
    bdraw.ellipse(
        [hx - h_rx, hy - h_ry, hx + h_rx, hy + h_ry],
        fill=(218, 151, 126, 255),
    )
    bdraw.arc(
        [hx - h_rx * 0.96, hy - h_ry * 1.02, hx + h_rx * 0.96, hy + h_ry * 0.65],
        start=180,
        end=355,
        fill=(62, 38, 29, 255),
        width=max(2, int(round(7.0 * s))),
    )
    eye_dx = h_rx * 0.35
    for ex in (hx - eye_dx, hx + eye_dx):
        bdraw.ellipse(
            [ex - sc(2.8), hy - sc(4.0), ex + sc(2.8), hy + sc(2.1)],
            fill=(35, 33, 43, 255),
        )
    bdraw.arc(
        [hx - sc(10), hy + sc(9), hx + sc(10), hy + sc(23)],
        start=12,
        end=168,
        fill=(123, 60, 59, 255),
        width=max(1, int(round(1.8 * s))),
    )

    # Splash cluster follows the subject but leaves hair and shoulders clear.
    splash_side = -1.0 if rng.uniform() < 0.5 else 1.0
    splash_cx = hx + splash_side * sc(rng.uniform(78, 104))
    splash_cy = hy + sc(rng.uniform(118, 170))
    for _ in range(int(rng.integers(28, 47))):
        dx = rng.normal(0.0, sc(21))
        dy = rng.normal(0.0, sc(32))
        radius = rng.uniform(1.1, 5.4) * scale * s
        if rng.uniform() < 0.2:
            radius *= 1.8
        color = (
            int(rng.integers(210, 251)),
            int(rng.integers(231, 255)),
            int(rng.integers(239, 256)),
            int(rng.integers(165, 246)),
        )
        px = splash_cx + dx
        py = splash_cy + dy
        sdraw.ellipse([px - radius, py - radius, px + radius, py + radius], fill=color)
        if rng.uniform() < 0.35:
            tail = radius * rng.uniform(1.4, 3.2)
            sdraw.line(
                [px, py, px + dx * 0.22, py - tail],
                fill=color,
                width=max(1, int(round(radius * 0.5))),
            )
    sdraw.ellipse(
        [
            splash_cx - sc(38),
            splash_cy + sc(22),
            splash_cx + sc(34),
            splash_cy + sc(43),
        ],
        fill=(226, 245, 250, 174),
    )

    body_hi = np.asarray(body, dtype=np.uint8).astype(np.float32) / 255.0
    hair_hi = np.asarray(hair, dtype=np.float32) / 255.0
    splash_hi = np.asarray(splash, dtype=np.uint8).astype(np.float32) / 255.0

    output_size = (width, height)
    body_rgba = _downsample_float(body_hi, output_size)
    body_rgba[..., :3] = np.clip(body_rgba[..., :3], 0.0, 1.0)
    body_rgba[..., 3] = np.clip(body_rgba[..., 3], 0.0, 1.0)
    hair_alpha = np.clip(_downsample_float(hair_hi, output_size), 0.0, 1.0)
    splash_rgba = _downsample_float(splash_hi, output_size)
    splash_rgba[..., :3] = np.clip(splash_rgba[..., :3], 0.0, 1.0)
    splash_rgba[..., 3] = np.clip(splash_rgba[..., 3], 0.0, 1.0)

    subject_alpha = body_rgba[..., 3]
    # A soft alpha fringe is useful for hair-edge and alpha-truth evaluation.
    hair_soft = np.clip((hair_alpha - 0.05) / 0.72, 0.0, 1.0)
    subject_alpha = np.maximum(subject_alpha, hair_soft)
    foreground_alpha = np.maximum(subject_alpha, splash_rgba[..., 3] * 0.94)

    subject_mask = subject_alpha >= 0.16
    hair_mask = (
        (hair_alpha >= 0.18)
        & (body_rgba[..., 0] < 0.70)
        & (subject_alpha >= 0.10)
    )
    splash_mask = splash_rgba[..., 3] >= 0.12

    return {
        "body_rgba": body_rgba,
        "subject_alpha": subject_alpha.astype(np.float32),
        "foreground_alpha": foreground_alpha.astype(np.float32),
        "subject_mask": subject_mask,
        "hair_mask": hair_mask,
        "splash_rgba": splash_rgba,
        "splash_mask": splash_mask,
        "center": (int(round(cx)), int(round(head_cy))),
        "head_radius": (int(round(head_rx)), int(round(head_ry))),
        "splash_bbox": _mask_bbox(splash_mask),
    }


def _make_transmission_layers(
    rng: np.random.Generator,
    width: int,
    height: int,
    center: tuple[int, int],
    head_radius: tuple[int, int],
) -> dict[str, np.ndarray]:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)

    # Glass reflections: bright diagonal bands plus a soft lens flare.
    angle = math.radians(float(rng.uniform(62.0, 77.0)))
    normal_x = math.cos(angle)
    normal_y = math.sin(angle)
    projection = xx * normal_x + yy * normal_y
    spacing = max(145.0, width * float(rng.uniform(0.34, 0.40)))
    phase = float(rng.uniform(0.0, spacing))
    folded = np.mod(projection + phase, spacing) - spacing * 0.5
    stripe_width = max(10.0, width * float(rng.uniform(0.017, 0.027)))
    stripe = np.clip(1.0 - np.abs(folded) / stripe_width, 0.0, 1.0)
    stripe = stripe**0.58
    wash_center = (width * float(rng.uniform(0.08, 0.28)), height * float(rng.uniform(0.05, 0.25)))
    wash = np.exp(
        -(
            (xx - wash_center[0]) ** 2 / (2.0 * (width * 0.24) ** 2)
            + (yy - wash_center[1]) ** 2 / (2.0 * (height * 0.35) ** 2)
        )
    )
    glass_alpha = (
        stripe * float(rng.uniform(0.17, 0.30)) + wash * 0.034
    ).astype(np.float32)
    glass_alpha *= float(0.92 + rng.uniform(-0.05, 0.05))

    # Water highlights: wavy specular ridges below the water line.
    water_line = int(height * float(rng.uniform(0.62, 0.67)))
    water_region = np.zeros((height, width), dtype=np.float32)
    water_region[water_line:] = 1.0
    ripple_phase = float(rng.uniform(0.0, math.tau))
    slope = float(rng.uniform(0.018, 0.035))
    wave = np.sin(yy * slope + xx * 0.021 + ripple_phase)
    fine = np.sin(yy * slope * 2.7 - xx * 0.044 + ripple_phase * 0.7)
    ridge = np.clip((wave * 0.68 + fine * 0.32 - 0.34) / 0.66, 0.0, 1.0)
    ridge = ridge**2.0
    vertical_reflection = np.exp(
        -((xx - center[0]) / max(width * 0.10, 1.0)) ** 2
    ) * np.clip((yy - water_line) / max(height - water_line, 1), 0.0, 1.0)
    water_alpha = water_region * (
        ridge * float(rng.uniform(0.16, 0.30)) + vertical_reflection * 0.065
    )
    water_alpha = water_alpha.astype(np.float32)

    # A protective transparent hood around the head.
    hcx = float(center[0] + rng.uniform(-2.0, 2.0))
    hcy = float(center[1] + rng.uniform(-1.0, 4.0))
    hrx = float(head_radius[0] * rng.uniform(1.42, 1.57))
    hry = float(head_radius[1] * rng.uniform(1.24, 1.40))
    ellipse = ((xx - hcx) / hrx) ** 2 + ((yy - hcy) / hry) ** 2
    inside = np.clip(1.0 - ellipse, 0.0, 1.0)
    rim = np.exp(-((np.sqrt(np.maximum(ellipse, 1e-6)) - 1.0) / 0.095) ** 2)
    hood_alpha = (
        (inside > 0.0).astype(np.float32) * 0.095
        + inside**0.8 * 0.055
        + rim * 0.22
    )
    hood_alpha *= float(rng.uniform(0.88, 1.08))
    hood_alpha = np.clip(hood_alpha, 0.0, 0.36).astype(np.float32)

    return {
        "glass_alpha": glass_alpha,
        "water_alpha": water_alpha,
        "hood_alpha": hood_alpha,
        "water_line": np.asarray(water_line, dtype=np.int32),
        "glass_angle": np.asarray(angle, dtype=np.float32),
        "glass_spacing": np.asarray(spacing, dtype=np.float32),
        "glass_phase": np.asarray(phase, dtype=np.float32),
        "glass_stripe_width": np.asarray(stripe_width, dtype=np.float32),
    }


def _mask_bbox(mask: np.ndarray) -> list[int]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return [0, 0, 0, 0]
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def _apply_overlay_color(
    image: np.ndarray,
    alpha: np.ndarray,
    color: tuple[float, float, float],
    gain: float = 1.0,
) -> np.ndarray:
    if not np.any(alpha > 0):
        return image
    color_array = np.asarray(color, dtype=np.float32)[None, None, :] / 255.0
    amount = np.clip(alpha * gain, 0.0, 0.96)[..., None]
    return image * (1.0 - amount) + color_array * amount


def _render_capture(
    rng: np.random.Generator,
    background: np.ndarray,
    subject: dict[str, np.ndarray | tuple[int, int] | list[int]],
    transmission: dict[str, np.ndarray],
) -> dict[str, np.ndarray]:
    height, width = background.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)

    railing = _draw_railing(rng, width, height).astype(np.float32) / 255.0
    base = background.astype(np.float32) / 255.0
    rail_alpha = railing[..., 3:4]
    base = base * (1.0 - rail_alpha) + railing[..., :3] * rail_alpha

    body = np.asarray(subject["body_rgba"], dtype=np.float32)
    body_alpha = body[..., 3:4]
    base = base * (1.0 - body_alpha) + body[..., :3] * body_alpha

    glass_alpha = np.asarray(transmission["glass_alpha"], dtype=np.float32)
    water_alpha = np.asarray(transmission["water_alpha"], dtype=np.float32)
    hood_alpha = np.asarray(transmission["hood_alpha"], dtype=np.float32)
    splash = np.asarray(subject["splash_rgba"], dtype=np.float32)
    splash_alpha = splash[..., 3].astype(np.float32)

    semi_alpha = np.maximum.reduce([glass_alpha, water_alpha, hood_alpha, splash_alpha])

    # Smooth refractive displacement, strongest where the transparent layer is thick.
    field_x = _smooth_random_field(rng, height, width, cell=18)
    field_y = _smooth_random_field(rng, height, width, cell=18)
    refraction_dx = (field_x * (0.20 + 0.85 * semi_alpha)).astype(np.float32)
    refraction_dy = (field_y * (0.20 + 0.85 * semi_alpha)).astype(np.float32)
    warped = _bilinear_sample(base, xx + refraction_dx, yy + refraction_dy)
    base = base * (1.0 - semi_alpha[..., None] * 0.42) + warped * (semi_alpha[..., None] * 0.42)

    # Composite material colors in physically plausible back-to-front order.
    base = _apply_overlay_color(base, glass_alpha, (126.0, 222.0, 250.0))
    base = _apply_overlay_color(base, hood_alpha, (135.0, 232.0, 208.0), 1.08)
    base = _apply_overlay_color(base, water_alpha, (32.0, 121.0, 214.0), 0.92)

    splash_alpha_full = np.clip(splash_alpha, 0.0, 1.0)[..., None]
    base = base * (1.0 - splash_alpha_full) + splash[..., :3] * splash_alpha_full

    # Fresnel highlights make the transparent barriers visible in the PNG.
    fresnel = (
        glass_alpha * np.clip((xx / width) * 0.22 + (yy / height) * 0.16, 0.0, 0.28)
        + water_alpha * 0.18
        + hood_alpha * 0.10
    )
    base = np.clip(base + fresnel[..., None], 0.0, 1.0)
    image = np.rint(base * 255.0).astype(np.uint8)

    thickness = (
        glass_alpha * 1.15
        + water_alpha * 0.72
        + hood_alpha * 1.55
        + splash_alpha * 0.65
    )
    thickness = thickness.astype(np.float32)

    foreground_alpha = np.asarray(subject["foreground_alpha"], dtype=np.float32)
    subject_mask = np.asarray(subject["subject_mask"], dtype=bool)
    hair_mask = np.asarray(subject["hair_mask"], dtype=bool)
    splash_mask = splash_alpha >= 0.18
    glass_mask = glass_alpha >= 0.075
    water_mask = water_alpha >= 0.200
    hood_mask = hood_alpha >= 0.030
    semi_mask = glass_mask | water_mask | hood_mask | splash_mask
    occlusion_mask = subject_mask & semi_mask
    foreground_mask = (
        (foreground_alpha >= 0.35)
        | splash_mask
        | hair_mask
    )

    return {
        "image": image,
        "semi_alpha": np.clip(semi_alpha, 0.0, 1.0).astype(np.float32),
        "foreground_alpha": np.clip(foreground_alpha, 0.0, 1.0).astype(np.float32),
        "glass_alpha": np.clip(glass_alpha, 0.0, 1.0).astype(np.float32),
        "water_alpha": np.clip(water_alpha, 0.0, 1.0).astype(np.float32),
        "hood_alpha": np.clip(hood_alpha, 0.0, 1.0).astype(np.float32),
        "splash_alpha": np.clip(splash_alpha, 0.0, 1.0).astype(np.float32),
        "thickness": thickness,
        "refraction_dx": refraction_dx,
        "refraction_dy": refraction_dy,
        "semi_mask": semi_mask,
        "glass_mask": glass_mask,
        "water_mask": water_mask,
        "hood_mask": hood_mask,
        "splash_mask": splash_mask,
        "subject_mask": subject_mask,
        "foreground_mask": foreground_mask,
        "hair_mask": hair_mask,
        "occlusion_mask": occlusion_mask,
    }


def _save_truth(
    directory: Path,
    image_id: str,
    group: str,
    image_relpath: str,
    generation: dict,
    layers: dict[str, np.ndarray],
    scene: dict,
) -> dict:
    ensure_dir(directory)
    write_alpha(layers["semi_alpha"], directory / "semi_alpha.png")
    write_npy(layers["semi_alpha"], directory / "semi_alpha.npy")
    write_alpha(layers["foreground_alpha"], directory / "foreground_alpha.png")
    write_npy(layers["foreground_alpha"], directory / "foreground_alpha.npy")
    write_npy(layers["glass_alpha"], directory / "glass_alpha.npy")
    write_npy(layers["water_alpha"], directory / "water_alpha.npy")
    write_npy(layers["splash_alpha"], directory / "splash_alpha.npy")
    write_npy(layers["hood_alpha"], directory / "hood_alpha.npy")
    write_npy(layers["thickness"], directory / "thickness.npy")
    write_npy(layers["refraction_dx"], directory / "refraction_dx.npy")
    write_npy(layers["refraction_dy"], directory / "refraction_dy.npy")

    mask_names = [
        "semi",
        "glass",
        "water",
        "hood",
        "splash",
        "subject",
        "foreground",
        "hair",
        "occlusion",
    ]
    for name in mask_names:
        write_mask(layers[f"{name}_mask"], directory / f"{name}_mask.png")

    statistics = {
        "foreground_alpha_mean": round(float(layers["foreground_alpha"].mean()), 6),
        "hair_pixels": int(layers["hair_mask"].sum()),
        "hood_pixels": int(layers["hood_mask"].sum()),
        "occlusion_pixels": int(layers["occlusion_mask"].sum()),
        "semi_pixels": int(layers["semi_mask"].sum()),
        "splash_pixels": int(layers["splash_mask"].sum()),
        "subject_pixels": int(layers["subject_mask"].sum()),
    }
    truth = {
        "schema": SCHEMA_DATASET,
        "image_id": image_id,
        "group": group,
        "image": image_relpath,
        "generation": generation,
        "scene": scene,
        "layers": {
            "semi_mask": "semi_mask.png",
            "glass_mask": "glass_mask.png",
            "water_mask": "water_mask.png",
            "hood_mask": "hood_mask.png",
            "splash_mask": "splash_mask.png",
            "subject_mask": "subject_mask.png",
            "foreground_mask": "foreground_mask.png",
            "hair_mask": "hair_mask.png",
            "occlusion_mask": "occlusion_mask.png",
            "semi_alpha": "semi_alpha.png",
            "semi_alpha_npy": "semi_alpha.npy",
            "foreground_alpha": "foreground_alpha.png",
            "foreground_alpha_npy": "foreground_alpha.npy",
            "glass_alpha_npy": "glass_alpha.npy",
            "water_alpha_npy": "water_alpha.npy",
            "splash_alpha_npy": "splash_alpha.npy",
            "hood_alpha_npy": "hood_alpha.npy",
            "thickness_npy": "thickness.npy",
            "refraction_dx_npy": "refraction_dx.npy",
            "refraction_dy_npy": "refraction_dy.npy",
        },
        "statistics": statistics,
    }
    write_json(truth, directory / "truth.json")
    return truth


def generate_dataset(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    groups: Iterable[str] | None = None,
    per_group: int = 1,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    supersample: int = DEFAULT_SUPERSAMPLE,
) -> dict:
    """Generate a complete deterministic dataset and its pixel-level truth."""

    if width < 64 or height < 64:
        raise ValueError("width and height must both be at least 64 pixels")
    if supersample < 1:
        raise ValueError("supersample must be >= 1")
    if per_group < 1:
        raise ValueError("per_group must be >= 1")

    output = ensure_dir(output_dir)
    data_dir = ensure_dir(output / "data")
    backgrounds_dir = ensure_dir(data_dir / "backgrounds")
    images_dir = ensure_dir(data_dir / "images")
    truth_root = ensure_dir(data_dir / "truth")

    selected_groups = _normalise_groups(groups)
    generation = {
        "schema": SCHEMA_DATASET,
        "generator": "deterministic-synthetic-park-capture",
        "seed": int(seed),
        "groups": selected_groups,
        "per_group": int(per_group),
        "width": int(width),
        "height": int(height),
        "supersample": int(supersample),
    }

    background_entries = []
    background_arrays = []
    for index in range(4):
        background = _make_background(seed, index, width, height)
        path = backgrounds_dir / f"theme_{index:02d}.png"
        write_rgb(background, path)
        background_arrays.append(background)
        background_entries.append(
            {
                "id": f"theme_{index:02d}",
                "path": path.relative_to(data_dir).as_posix(),
                "sha256": sha256_file(path),
                "variant": index,
            }
        )

    manifest_images = []
    groups_manifest: dict[str, dict] = {}
    global_index = 0
    for group in selected_groups:
        image_ids = []
        indices = []
        for group_index in range(per_group):
            image_id = f"{group}_{group_index + 1:03d}"
            image_ids.append(image_id)
            indices.append(global_index)
            rng = _image_rng(seed, group, global_index)
            background_index = global_index % len(background_arrays)
            background = background_arrays[background_index]

            subject = _render_subject(rng, width, height, supersample)
            center = tuple(subject["center"])  # type: ignore[arg-type]
            head_radius = tuple(subject["head_radius"])  # type: ignore[arg-type]
            transmission = _make_transmission_layers(
                rng, width, height, center, head_radius
            )
            layers = _render_capture(rng, background, subject, transmission)

            image_path = images_dir / f"{image_id}.png"
            write_rgb(layers["image"], image_path)
            truth_dir = truth_root / image_id
            scene = {
                "background_variant": int(background_index),
                "subject_center": [int(center[0]), int(center[1])],
                "head_radius": [int(head_radius[0]), int(head_radius[1])],
                "water_line": int(transmission["water_line"]),
                "splash_bbox": list(subject["splash_bbox"]),
                "glass_normal_degrees": round(
                    math.degrees(float(transmission["glass_angle"])), 6
                ),
                "glass_spacing": round(float(transmission["glass_spacing"]), 6),
            }
            truth = _save_truth(
                truth_dir,
                image_id,
                group,
                f"../images/{image_id}.png",
                generation,
                layers,
                scene,
            )
            manifest_images.append(
                {
                    "id": image_id,
                    "group": group,
                    "group_index": len(groups_manifest),
                    "group_global_index": group_index,
                    "index_in_group": group_index,
                    "group_index_in_group": group_index,
                    "global_index": global_index,
                    "image": image_path.relative_to(data_dir).as_posix(),
                    "image_sha256": sha256_file(image_path),
                    "background": background_entries[background_index]["path"],
                    "truth": f"truth/{image_id}/truth.json",
                    "truth_dir": f"truth/{image_id}",
                    "scene_variant": global_index,
                    "time_range": list(GROUP_TIME_RANGES.get(group, (0, 24))),
                    "features": {
                        "has_glass": True,
                        "has_water": True,
                        "has_hood": True,
                        "has_splash": True,
                        "has_hair": True,
                        "has_occlusion": True,
                    },
                    "statistics": truth["statistics"],
                }
            )
            global_index += 1

        groups_manifest[group] = {
            "image_ids": image_ids,
            "interval": [indices[0], indices[-1]],
            "time_range": list(GROUP_TIME_RANGES.get(group, (0, 24))),
        }
        for image in manifest_images:
            if image["group"] == group:
                image["affected_interval"] = list(groups_manifest[group]["interval"])

    manifest = {
        "schema": SCHEMA_DATASET,
        "generator": generation,
        "backgrounds": background_entries,
        "groups": groups_manifest,
        "images": manifest_images,
    }
    write_json(manifest, data_dir / "manifest.json")
    return {
        "dataset_dir": str(data_dir),
        "manifest": str(data_dir / "manifest.json"),
        "seed": int(seed),
        "image_count": len(manifest_images),
        "groups": selected_groups,
        "truth_fingerprint": truth_fingerprint(data_dir),
    }


__all__ = ["generate_dataset"]
