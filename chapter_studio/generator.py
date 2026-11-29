from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .model import ChapterProject, Layer, TextRegion
from .utils import boundary_mask, clamp01, dilate_bool


GENERATOR_VERSION = "chapter-studio-generator/1.0"


@dataclass(frozen=True)
class Palette:
    branch_name: str
    sky_top: tuple[float, float, float]
    sky_bottom: tuple[float, float, float]
    horizon: tuple[float, float, float]
    accent: tuple[float, float, float]
    character: tuple[float, float, float]
    object: tuple[float, float, float]
    glow: tuple[float, float, float]


PALETTES = (
    Palette(
        "The Lantern Remembers",
        (0.020, 0.055, 0.095),
        (0.095, 0.225, 0.235),
        (0.16, 0.31, 0.28),
        (0.93, 0.68, 0.31),
        (0.09, 0.18, 0.27),
        (1.00, 0.63, 0.23),
        (1.00, 0.79, 0.43),
    ),
    Palette(
        "A Path Through Moss",
        (0.025, 0.075, 0.055),
        (0.14, 0.28, 0.18),
        (0.26, 0.36, 0.20),
        (0.83, 0.77, 0.34),
        (0.12, 0.24, 0.17),
        (0.96, 0.58, 0.26),
        (0.66, 0.95, 0.53),
    ),
    Palette(
        "The Violet Hour",
        (0.045, 0.025, 0.095),
        (0.19, 0.095, 0.25),
        (0.31, 0.16, 0.31),
        (0.96, 0.45, 0.54),
        (0.18, 0.12, 0.30),
        (0.82, 0.40, 0.92),
        (0.94, 0.51, 0.83),
    ),
    Palette(
        "Where the River Ends",
        (0.015, 0.040, 0.080),
        (0.075, 0.19, 0.29),
        (0.17, 0.27, 0.36),
        (0.76, 0.87, 0.96),
        (0.10, 0.17, 0.25),
        (0.62, 0.84, 1.00),
        (0.56, 0.83, 1.00),
    ),
)


def _rng(seed: int, chapter: int, salt: str) -> np.random.Generator:
    salt_value = int.from_bytes(
        hashlib.sha256(salt.encode("utf-8")).digest()[:8], "little"
    )
    sequence = np.random.SeedSequence([seed, chapter, salt_value])
    return np.random.Generator(np.random.PCG64(sequence))


def _draw_soft_mask(
    width: int,
    height: int,
    draw_fn: Callable[[ImageDraw.ImageDraw, int], None],
    supersample: int = 2,
) -> tuple[np.ndarray, np.ndarray]:
    scale = supersample
    image = Image.new("L", (width * scale, height * scale), 0)
    draw = ImageDraw.Draw(image)
    draw_fn(draw, scale)
    resized = image.resize((width, height), Image.Resampling.LANCZOS)
    alpha = np.asarray(resized, dtype=np.float32) / 255.0
    print_mask = np.asarray(
        image.resize((width, height), Image.Resampling.BOX), dtype=np.uint8
    )
    truth = print_mask >= 128
    return alpha, truth


def _rgba_from_parts(
    rgb: np.ndarray, alpha: np.ndarray
) -> np.ndarray:
    rgba = np.zeros((*alpha.shape, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)
    rgba[:, :, 3] = np.clip(alpha, 0.0, 1.0)
    return rgba


def _over(destination: np.ndarray, source: np.ndarray) -> np.ndarray:
    """Straight-alpha source-over used while constructing individual layers."""
    dst_a = destination[:, :, 3:4]
    src_a = source[:, :, 3:4]
    out_a = src_a + dst_a * (1.0 - src_a)
    out_rgb = np.zeros_like(destination[:, :, :3])
    nonzero = out_a[:, :, 0] > 1.0e-8
    numerator = (
        source[:, :, :3] * src_a
        + destination[:, :, :3] * dst_a * (1.0 - src_a)
    )
    out_rgb[nonzero] = numerator[nonzero] / out_a[nonzero]
    result = destination.copy()
    result[:, :, :3] = np.clip(out_rgb, 0.0, 1.0)
    result[:, :, 3] = np.clip(out_a[:, :, 0], 0.0, 1.0)
    return result


def _vertical_gradient(
    height: int,
    width: int,
    top: tuple[float, float, float],
    bottom: tuple[float, float, float],
) -> np.ndarray:
    t = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    top_array = np.asarray(top, dtype=np.float32)[None, None, :]
    bottom_array = np.asarray(bottom, dtype=np.float32)[None, None, :]
    return np.broadcast_to(
        top_array * (1.0 - t) + bottom_array * t, (height, width, 3)
    ).copy()


def _smooth_noise(
    rng: np.random.Generator, height: int, width: int, cell: int
) -> np.ndarray:
    low_h = max(2, height // cell + 2)
    low_w = max(2, width // cell + 2)
    low = rng.normal(0.0, 1.0, (low_h, low_w)).astype(np.float32)
    image = Image.fromarray(low, mode="F").resize(
        (width, height), Image.Resampling.BICUBIC
    )
    result = np.array(image, dtype=np.float32, copy=True)
    result -= result.min()
    span = result.max() - result.min()
    if span > 0.0:
        result /= span
    return result


def _radial(
    height: int,
    width: int,
    cx: float,
    cy: float,
    radius: float,
    softness: float = 1.0,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    distance = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    value = np.clip(1.0 - distance / max(radius, 1.0), 0.0, 1.0)
    return np.power(value, softness).astype(np.float32)


def _make_background(
    palette: Palette, width: int, height: int, rng: np.random.Generator
) -> np.ndarray:
    gradient = _vertical_gradient(height, width, palette.sky_top, palette.sky_bottom)
    coarse = _smooth_noise(rng, height, width, max(18, width // 24))
    fine = _smooth_noise(rng, height, width, max(3, width // 120))
    texture = (coarse - 0.5) * 0.09 + (fine - 0.5) * 0.018
    rgb = clamp01(gradient + texture[:, :, None])

    sun_x = width * (0.73 + float(rng.uniform(-0.04, 0.04)))
    sun_y = height * (0.35 + float(rng.uniform(-0.03, 0.03)))
    sun = _radial(height, width, sun_x, sun_y, width * 0.34, 1.85)
    accent = np.asarray(palette.accent, dtype=np.float32)
    rgb = clamp01(rgb + sun[:, :, None] * accent[None, None, :] * 0.30)

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    horizon_y = height * (0.61 + float(rng.uniform(-0.02, 0.02)))
    ridge = (
        horizon_y
        + np.sin(xx / width * 8.2 + float(rng.uniform(0.0, 6.28))) * height * 0.025
        + np.sin(xx / width * 19.0 + 1.7) * height * 0.010
    )
    mountain = yy > ridge
    horizon_color = np.asarray(palette.horizon, dtype=np.float32)
    rgb[mountain] = np.clip(
        rgb[mountain] * 0.50 + horizon_color[None, :] * 0.50, 0.0, 1.0
    )
    water = yy > horizon_y + height * 0.17
    shimmer = (
        np.sin(yy * 0.10 + xx * 0.07) * 0.5 + 0.5
    ) * _radial(height, width, sun_x, horizon_y + height * 0.18, width * 0.28, 1.2)
    rgb[water] = np.clip(
        rgb[water] * 0.88 + accent[None, :] * shimmer[water, None] * 0.10,
        0.0,
        1.0,
    )
    alpha = np.full((height, width), 0.94, dtype=np.float32)
    return _rgba_from_parts(rgb, alpha)


def _make_ambient_multiply(
    palette: Palette, width: int, height: int, rng: np.random.Generator
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = (xx - width * 0.5) / (width * 0.5)
    ny = (yy - height * 0.5) / (height * 0.5)
    vignette = np.clip((nx * nx + ny * ny) * 0.46, 0.0, 1.0)
    blotch = _smooth_noise(rng, height, width, max(28, width // 18))
    alpha = np.clip(0.08 + vignette * 0.46 + (blotch - 0.5) * 0.12, 0.0, 0.62)
    dark = np.asarray(
        (
            palette.sky_top[0] * 0.42 + 0.012,
            palette.sky_top[1] * 0.42 + 0.016,
            palette.sky_top[2] * 0.42 + 0.025,
        ),
        dtype=np.float32,
    )
    rgb = np.broadcast_to(dark[None, None, :], (height, width, 3)).copy()
    return _rgba_from_parts(rgb, alpha)


def _make_atmosphere_screen(
    palette: Palette, width: int, height: int, rng: np.random.Generator
) -> np.ndarray:
    mist = _smooth_noise(rng, height, width, max(32, width // 14))
    band = _radial(height, width, width * 0.52, height * 0.48, width * 0.72, 0.65)
    alpha = np.clip((mist * 0.55 + band * 0.50 - 0.28) * 0.82, 0.0, 0.52)
    color = np.asarray(
        (
            palette.accent[0] * 0.54 + 0.18,
            palette.accent[1] * 0.48 + 0.22,
            palette.accent[2] * 0.40 + 0.30,
        ),
        dtype=np.float32,
    )
    rgb = np.broadcast_to(color[None, None, :], (height, width, 3)).copy()
    return _rgba_from_parts(rgb, alpha)


def _character_geometry(width: int, height: int):
    sx = width / 640.0
    sy = height / 360.0

    def draw(draw: ImageDraw.ImageDraw, scale: int) -> None:
        def point(x: float, y: float) -> tuple[int, int]:
            return (int(round(x * sx * scale)), int(round(y * sy * scale)))

        polygon = [
            point(362, 360),
            point(362, 247),
            point(378, 195),
            point(402, 166),
            point(461, 166),
            point(489, 199),
            point(505, 249),
            point(508, 360),
        ]
        draw.polygon(polygon, fill=255)
        draw.ellipse(
            [point(390, 47)[0], point(390, 47)[1], point(469, 157)[0], point(469, 157)[1]],
            fill=255,
        )
        draw.polygon(
            [
                point(389, 105),
                point(397, 55),
                point(430, 39),
                point(467, 58),
                point(476, 112),
                point(458, 76),
                point(421, 68),
                point(402, 84),
            ],
            fill=255,
        )
        draw.rectangle(
            [point(417, 143)[0], point(417, 143)[1], point(447, 178)[0], point(447, 178)[1]],
            fill=255,
        )
        draw.polygon(
            [
                point(363, 249),
                point(336, 295),
                point(349, 353),
                point(382, 360),
            ],
            fill=255,
        )
        draw.polygon(
            [
                point(503, 245),
                point(531, 294),
                point(516, 355),
                point(485, 360),
            ],
            fill=255,
        )

    return draw


def _object_geometry(width: int, height: int):
    sx = width / 640.0
    sy = height / 360.0

    def draw(draw: ImageDraw.ImageDraw, scale: int) -> None:
        def point(x: float, y: float) -> tuple[int, int]:
            return (int(round(x * sx * scale)), int(round(y * sy * scale)))

        draw.rounded_rectangle(
            [
                point(119, 237)[0],
                point(119, 237)[1],
                point(194, 320)[0],
                point(194, 320)[1],
            ],
            radius=int(24 * min(sx, sy) * scale),
            fill=255,
        )
        draw.rectangle(
            [point(133, 217)[0], point(133, 217)[1], point(180, 239)[0], point(180, 239)[1]],
            fill=255,
        )
        draw.line(
            [point(157, 185), point(157, 218)],
            fill=255,
            width=max(1, int(3 * min(sx, sy) * scale)),
        )
        draw.polygon(
            [
                point(150, 320),
                point(162, 320),
                point(158, 339),
                point(146, 339),
            ],
            fill=255,
        )

    return draw


def _make_character(
    palette: Palette, width: int, height: int
) -> tuple[np.ndarray, np.ndarray]:
    alpha, truth = _draw_soft_mask(
        width, height, _character_geometry(width, height), supersample=2
    )
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    base = np.asarray(palette.character, dtype=np.float32)
    highlight = np.asarray(palette.accent, dtype=np.float32)
    t = np.clip((yy - height * 0.10) / (height * 0.90), 0.0, 1.0)
    rgb = (
        base[None, None, :] * (0.72 + 0.28 * (1.0 - t[:, :, None]))
        + highlight[None, None, :] * 0.12 * (1.0 - t[:, :, None])
    )
    rgb = clamp01(rgb)

    ring = dilate_bool(truth, max(1, int(round(width / 320)))) & ~truth
    ring_image = Image.fromarray((ring.astype(np.float32) * 255).astype(np.uint8))
    ring_soft = (
        np.asarray(ring_image.filter(ImageFilter.GaussianBlur(0.55)), dtype=np.float32)
        / 255.0
    )
    stroke = _rgba_from_parts(
        np.broadcast_to(
            (
                palette.glow[0] * 0.72 + 0.12,
                palette.glow[1] * 0.82 + 0.10,
                palette.glow[2] * 0.92 + 0.08,
            ),
            (height, width, 3),
        ).copy(),
        ring_soft * 0.62,
    )

    shift_x = max(4, int(round(width * 0.020)))
    shift_y = max(4, int(round(height * 0.030)))
    shadow_alpha = np.zeros((height, width), dtype=np.float32)
    source = (alpha * 255).astype(np.uint8)
    shadow_base = np.zeros((height, width), dtype=np.uint8)
    y0, y1 = shift_y, height
    x0, x1 = shift_x, width
    shadow_base[y0:y1, x0:x1] = source[0 : y1 - y0, 0 : x1 - x0]
    shadow_image = Image.fromarray(shadow_base).filter(ImageFilter.GaussianBlur(8.5))
    shadow_alpha = np.asarray(shadow_image, dtype=np.float32) / 255.0 * 0.42
    shadow = _rgba_from_parts(
        np.broadcast_to((0.008, 0.014, 0.030), (height, width, 3)).copy(),
        shadow_alpha,
    )

    fill = _rgba_from_parts(rgb, alpha)
    character = np.zeros((height, width, 4), dtype=np.float32)
    character = _over(character, shadow)
    character = _over(character, stroke)
    character = _over(character, fill)

    face_alpha = _radial(
        height, width, width * 0.675, height * 0.285, width * 0.052, 1.0
    )
    face_alpha *= alpha
    face = _rgba_from_parts(
        np.broadcast_to((0.92, 0.72, 0.57), (height, width, 3)).copy(),
        face_alpha * 0.62,
    )
    character = _over(character, face)
    return character, truth


def _make_object(
    palette: Palette, width: int, height: int
) -> tuple[np.ndarray, np.ndarray]:
    alpha, truth = _draw_soft_mask(
        width, height, _object_geometry(width, height), supersample=2
    )
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    object_color = np.asarray(palette.object, dtype=np.float32)
    shade = 0.78 + 0.22 * np.clip(
        (xx - width * 0.18) / (width * 0.14), 0.0, 1.0
    )
    rgb = clamp01(object_color[None, None, :] * shade[:, :, None])

    ring = dilate_bool(truth, max(1, int(round(width / 420)))) & ~truth
    stroke = _rgba_from_parts(
        np.broadcast_to((1.0, 0.84, 0.53), (height, width, 3)).copy(),
        ring.astype(np.float32) * 0.68,
    )
    shadow = _rgba_from_parts(
        np.broadcast_to((0.02, 0.025, 0.02), (height, width, 3)).copy(),
        _radial(
            height,
            width,
            width * 0.25,
            height * 0.89,
            width * 0.085,
            1.5,
        )
        * 0.34,
    )
    fill = _rgba_from_parts(rgb, alpha)
    layer = np.zeros((height, width, 4), dtype=np.float32)
    layer = _over(layer, shadow)
    layer = _over(layer, stroke)
    layer = _over(layer, fill)

    core = _radial(
        height, width, width * 0.245, height * 0.77, width * 0.036, 1.2
    )
    core_rgba = _rgba_from_parts(
        np.broadcast_to((1.0, 0.93, 0.68), (height, width, 3)).copy(),
        core * alpha * 0.58,
    )
    layer = _over(layer, core_rgba)
    return layer, truth


def _make_glow(
    palette: Palette, width: int, height: int, rng: np.random.Generator
) -> np.ndarray:
    glow = np.asarray(palette.glow, dtype=np.float32)
    alpha = np.zeros((height, width), dtype=np.float32)
    blobs = (
        (0.245, 0.765, 0.180, 0.82, 1.7),
        (0.690, 0.275, 0.220, 0.54, 2.0),
        (0.525, 0.845, 0.260, 0.34, 2.2),
        (0.400, 0.560, 0.150, 0.20, 2.8),
    )
    for cx, cy, radius, strength, softness in blobs:
        jitter_x = float(rng.uniform(-0.012, 0.012))
        jitter_y = float(rng.uniform(-0.010, 0.010))
        alpha += _radial(
            height,
            width,
            width * (cx + jitter_x),
            height * (cy + jitter_y),
            width * radius,
            softness,
        ) * strength
    streak = _radial(
        height, width, width * 0.30, height * 0.58, width * 0.23, 1.0
    ) * _radial(height, width, width * 0.44, height * 0.62, width * 0.19, 1.2)
    alpha += streak * 0.11
    alpha = np.clip(alpha, 0.0, 0.92)
    rgb = np.broadcast_to(glow[None, None, :], (height, width, 3)).copy()
    cool = _radial(height, width, width * 0.69, height * 0.27, width * 0.20, 1.8)
    rgb[:, :, 0] = np.clip(rgb[:, :, 0] * (1.0 - cool * 0.50) + cool * 0.34, 0.0, 1.0)
    rgb[:, :, 1] = np.clip(rgb[:, :, 1] * (1.0 - cool * 0.22) + cool * 0.60, 0.0, 1.0)
    rgb[:, :, 2] = np.clip(rgb[:, :, 2] * (1.0 - cool * 0.10) + cool * 0.94, 0.0, 1.0)
    return _rgba_from_parts(rgb, alpha)


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    names = (
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        "DejaVuSans.ttf",
    )
    search_roots = (
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/dejavu"),
    )
    for name in names:
        for root in search_roots:
            candidate = root / name
            if candidate.exists():
                try:
                    return ImageFont.truetype(str(candidate), size=size)
                except OSError:
                    pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _make_text(
    palette: Palette, width: int, height: int
) -> tuple[np.ndarray, list[TextRegion]]:
    sx = width / 640.0
    sy = height / 360.0
    scale = min(sx, sy)
    specs = (
        (
            "chapter_kicker",
            "chapter kicker",
            "CHAPTER III  //  THE LANTERN REMEMBERS",
            (36, 27),
            max(10, int(round(16 * scale))),
            True,
            (0.95, 0.90, 0.74),
        ),
        (
            "dialogue_01",
            "dialogue line 1",
            "\u201cDo you hear the river calling your name?\u201d",
            (76, 274),
            max(12, int(round(20 * scale))),
            False,
            (0.99, 0.83, 0.50),
        ),
        (
            "dialogue_02",
            "dialogue line 2",
            "The lantern flickers. A path opens in the dark.",
            (78, 311),
            max(10, int(round(15 * scale))),
            False,
            (0.91, 0.95, 0.95),
        ),
    )
    layer = np.zeros((height, width, 4), dtype=np.float32)
    regions: list[TextRegion] = []
    for region_id, label, text, position, font_size, bold, color in specs:
        font = _font(font_size, bold=bold)
        x = int(round(position[0] * sx))
        y = int(round(position[1] * sy))
        bbox = font.getbbox(text)
        text_width = int(bbox[2] - bbox[0])
        text_height = int(bbox[3] - bbox[1])
        pad = max(2, int(round(3 * scale)))
        rect = (
            x - pad,
            y - pad,
            min(width, x + text_width + pad) - (x - pad),
            min(height, y + text_height + pad) - (y - pad),
        )
        mask_image = Image.new("L", (width, height), 0)
        mask_draw = ImageDraw.Draw(mask_image)
        mask_draw.text((x, y), text, font=font, fill=255)
        mask = np.asarray(mask_image, dtype=np.float32) / 255.0

        shadow_image = Image.new("L", (width, height), 0)
        shadow_draw = ImageDraw.Draw(shadow_image)
        shadow_draw.text(
            (x + max(1, int(round(2 * scale))), y + max(1, int(round(2 * scale)))),
            text,
            font=font,
            fill=255,
        )
        shadow_mask = (
            np.asarray(shadow_image, dtype=np.float32)
            / 255.0
            * 0.74
        )
        shadow = _rgba_from_parts(
            np.broadcast_to((0.010, 0.015, 0.022), (height, width, 3)).copy(),
            shadow_mask,
        )
        main_color = np.asarray(color, dtype=np.float32)
        main = _rgba_from_parts(
            np.broadcast_to(main_color[None, None, :], (height, width, 3)).copy(),
            mask * 0.96,
        )
        layer = _over(layer, shadow)
        layer = _over(layer, main)
        regions.append(
            TextRegion(
                region_id=region_id,
                label=label,
                rect=rect,
                text=text,
                color=color,
                font_size=font_size,
            )
        )

    return layer, regions


def generate_chapter(
    seed: int = 20261130,
    chapter: int = 3,
    width: int = 640,
    height: int = 360,
) -> ChapterProject:
    if chapter < 1:
        raise ValueError("chapter must be >= 1")
    if width < 240 or height < 160:
        raise ValueError("Canvas must be at least 240x160")

    palette = PALETTES[(chapter - 1) % len(PALETTES)]
    rng_bg = _rng(seed, chapter, "background")
    rng_ambient = _rng(seed, chapter, "ambient")
    rng_atmosphere = _rng(seed, chapter, "atmosphere")
    rng_glow = _rng(seed, chapter, "glow")

    background = _make_background(palette, width, height, rng_bg)
    ambient = _make_ambient_multiply(palette, width, height, rng_ambient)
    atmosphere = _make_atmosphere_screen(palette, width, height, rng_atmosphere)
    character, character_truth = _make_character(palette, width, height)
    object_layer, object_truth = _make_object(palette, width, height)
    glow = _make_glow(palette, width, height, rng_glow)
    text, text_regions = _make_text(palette, width, height)

    foreground_mask = character_truth | object_truth
    foreground_outline = boundary_mask(foreground_mask)

    layers = [
        Layer(
            "background",
            "Chapter background",
            "background",
            "normal",
            0.94,
            background,
        ),
        Layer(
            "ambient_multiply",
            "Ambient shadow wash",
            "ambient",
            "multiply",
            0.58,
            ambient,
        ),
        Layer(
            "atmosphere_screen",
            "Atmospheric haze",
            "atmosphere",
            "screen",
            0.32,
            atmosphere,
        ),
        Layer(
            "character",
            "Character portrait with stroke and soft shadow",
            "character",
            "normal",
            0.98,
            character,
        ),
        Layer(
            "interactive_object",
            "Interactive lantern",
            "interactive_object",
            "normal",
            0.92,
            object_layer,
        ),
        Layer(
            "light_glow",
            "Additive lantern glow",
            "glow",
            "add",
            0.72,
            glow,
        ),
        Layer(
            "text_layout",
            "Typography layout",
            "typography",
            "normal",
            0.96,
            text,
        ),
    ]

    return ChapterProject(
        seed=int(seed),
        chapter=int(chapter),
        chapter_id=f"chapter_{chapter:02d}",
        branch_name=palette.branch_name,
        width=width,
        height=height,
        layers=layers,
        foreground_mask=foreground_mask,
        foreground_outline=foreground_outline,
        text_regions=text_regions,
        metadata={
            "generator_version": GENERATOR_VERSION,
            "palette": list(palette.accent),
            "foreground_definition": (
                "Analytic union of the character silhouette and interactive "
                "lantern silhouette, before soft shadow and stroke expansion."
            ),
            "text_geometry_source": "Pillow glyph mask; rectangles are analytic.",
            "canvas_alpha_note": (
                "The background is a 94%-opaque UI plate so premultiplied edge "
                "behavior remains observable."
            ),
        },
    )

