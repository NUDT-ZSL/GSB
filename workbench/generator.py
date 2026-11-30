"""Deterministic latent-step generation and procedural decoder."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .image_utils import (
    ensure_rgb,
    image_pixel_sha256,
    luminance,
    rgb_to_hsv,
)
from .settings import canonical_json


SHOT_PROFILES = {
    "大特写": {"height": 0.96, "width": 0.62, "y": 0.02, "full_body": False},
    "特写": {"height": 0.84, "width": 0.54, "y": 0.06, "full_body": False},
    "近景": {"height": 0.70, "width": 0.48, "y": 0.17, "full_body": False},
    "中近景": {"height": 0.62, "width": 0.44, "y": 0.23, "full_body": False},
    "中景": {"height": 0.55, "width": 0.42, "y": 0.29, "full_body": False},
    "中全景": {"height": 0.49, "width": 0.38, "y": 0.33, "full_body": True},
    "全景": {"height": 0.44, "width": 0.34, "y": 0.39, "full_body": True},
    "远景": {"height": 0.34, "width": 0.27, "y": 0.49, "full_body": True},
    "大远景": {"height": 0.26, "width": 0.21, "y": 0.56, "full_body": True},
}


def derived_shot_seed(task_seed: int, ordinal: int, shot_number: int | None, version: str) -> int:
    digest = hashlib.sha256(
        f"{int(task_seed)}:{int(ordinal)}:{shot_number}:{version}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:4], "little")


def _cover_resize(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    width, height = size
    source_width, source_height = image.size
    scale = max(width / source_width, height / source_height)
    resized_width = max(width, int(round(source_width * scale)))
    resized_height = max(height, int(round(source_height * scale)))
    resized = image.resize(
        (resized_width, resized_height), resample=Image.Resampling.LANCZOS
    )
    left = max(0, (resized_width - width) // 2)
    top = max(0, (resized_height - height) // 2)
    return resized.crop((left, top, left + width, top + height))


def _median_color(array: np.ndarray, region: tuple[float, float, float, float]) -> np.ndarray:
    height, width = array.shape[:2]
    left = int(region[0] * width)
    top = int(region[1] * height)
    right = int((region[0] + region[2]) * width)
    bottom = int((region[1] + region[3]) * height)
    patch = array[top:bottom, left:right].reshape(-1, 3)
    if patch.size == 0:
        return np.asarray([110, 110, 110], dtype=np.float64)
    return np.median(patch, axis=0).astype(np.float64)


def _character_palette(
    character_image: Image.Image | None,
    character_name: str,
    fallback_image: Image.Image,
) -> dict[str, list[int]]:
    source = character_image or fallback_image
    array = np.asarray(ensure_rgb(source).resize((256, 256)), dtype=np.float64)
    if character_image is not None:
        skin = _median_color(array, (0.40, 0.24, 0.20, 0.20))
        hair = _median_color(array, (0.34, 0.10, 0.32, 0.14))
        cloth = _median_color(array, (0.28, 0.62, 0.44, 0.30))
        accent = _median_color(array, (0.04, 0.44, 0.14, 0.40))
    else:
        digest = hashlib.sha256(character_name.encode("utf-8")).digest()
        base_hue = (digest[0] / 255.0) * 360.0
        hsv = np.asarray([base_hue, 0.46, 0.42])
        from .image_utils import hsv_to_rgb

        base = (hsv_to_rgb(hsv) * 255.0).round().astype(np.float64)
        skin = np.asarray([205, 171, 145], dtype=np.float64)
        hair = base * 0.35
        cloth = base
        accent = np.clip(base + 38.0, 0.0, 255.0)
    skin = np.clip(skin, 28.0, 242.0)
    hair = np.clip(hair * 0.72, 8.0, 120.0)
    cloth = np.clip(cloth, 12.0, 235.0)
    accent = np.clip(accent, 16.0, 245.0)
    return {
        "skin": [int(round(value)) for value in skin],
        "hair": [int(round(value)) for value in hair],
        "cloth": [int(round(value)) for value in cloth],
        "accent": [int(round(value)) for value in accent],
    }


def _grade_scene(
    scene: Image.Image,
    style_reference: Image.Image,
    style_config: dict[str, Any],
) -> np.ndarray:
    source = np.asarray(_cover_resize(scene, (512, 288)), dtype=np.float64) / 255.0
    style_pixels = np.asarray(
        _cover_resize(style_reference, (512, 288)), dtype=np.float64
    ) / 255.0
    source_luminance = luminance(source)[..., None]
    target = np.asarray(style_config["target_rgb"], dtype=np.float64) / 255.0
    tinted = target * (0.30 + 1.10 * source_luminance)
    graded = 0.50 * source + 0.38 * tinted + 0.12 * style_pixels
    return np.asarray(
        Image.fromarray(np.uint8(np.clip(graded * 255.0, 0.0, 255.0))).resize(
            (512, 288), resample=Image.Resampling.BICUBIC
        ),
        dtype=np.float64,
    ) / 255.0


def _latent_condition_field(
    condition_vector: list[float],
    channels: int,
    height: int,
    width: int,
    seed: int,
) -> np.ndarray:
    vector = np.asarray(condition_vector, dtype=np.float64)
    rng = np.random.RandomState(seed ^ 0x9E3779B9)
    projection = rng.normal(
        0.0, 1.0 / np.sqrt(vector.size), (vector.size, channels * height * width)
    )
    field = (vector @ projection).reshape(channels, height, width)
    for channel in range(channels):
        field[channel] = (
            field[channel] - field[channel].mean()
        ) / max(float(field[channel].std()), 1e-9)
    return field


def _sha_float_array(array: np.ndarray) -> str:
    rounded = np.round(np.asarray(array, dtype=np.float64), 8).astype("<f8")
    return hashlib.sha256(rounded.tobytes()).hexdigest()


def _run_latent_steps(
    condition_vector: list[float],
    shot_seed: int,
    latent_config: dict[str, Any],
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    channels = int(latent_config["channels"])
    height = int(latent_config["height"])
    width = int(latent_config["width"])
    steps = int(latent_config["steps"])
    rng = np.random.RandomState(shot_seed)
    condition_field = _latent_condition_field(
        condition_vector, channels, height, width, shot_seed
    )
    latent = 0.70 * condition_field + 0.30 * rng.normal(
        0.0, 1.0, (channels, height, width)
    )
    schedule = np.linspace(
        float(latent_config["noise_start"]),
        float(latent_config["noise_end"]),
        steps,
    )
    strength = float(latent_config["condition_strength"])
    logs: list[dict[str, Any]] = []
    for step_index, sigma in enumerate(schedule):
        noise = rng.normal(0.0, 1.0, latent.shape)
        noise_sha = _sha_float_array(noise)
        noisy = latent + float(sigma) * noise
        predicted_noise = 0.68 * noise + 0.32 * (
            latent - condition_field
        )
        latent = noisy - float(sigma) * predicted_noise
        latent = (1.0 - strength) * latent + strength * condition_field
        logs.append(
            {
                "step": step_index,
                "sigma": round(float(sigma), 8),
                "noise_sha256": noise_sha,
                "latent_sha256": _sha_float_array(latent),
                "latent_mean": round(float(latent.mean()), 8),
                "latent_std": round(float(latent.std()), 8),
            }
        )
    return latent, logs


def _upsample_latent(latent: np.ndarray, width: int, height: int) -> np.ndarray:
    channels = []
    for channel in latent:
        image = Image.fromarray(channel.astype(np.float32), mode="F")
        resized = np.asarray(
            image.resize((width, height), resample=Image.Resampling.BICUBIC),
            dtype=np.float64,
        )
        channels.append(resized)
    return np.stack(channels, axis=-1)


def _draw_environment(
    canvas: np.ndarray,
    shot: dict[str, Any],
    style_config: dict[str, Any],
    rng: np.random.RandomState,
) -> np.ndarray:
    height, width = canvas.shape[:2]
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    location = shot.get("location") or ""
    target_rgb = tuple(int(value) for value in style_config["target_rgb"])

    horizon = int(height * (0.58 + rng.uniform(-0.06, 0.06)))
    if any(word in location for word in ("天台", "屋顶", "roof", "Rooftop")):
        skyline_top = horizon
        for index in range(26):
            building_width = int(width * rng.uniform(0.018, 0.052))
            building_height = int(height * rng.uniform(0.035, 0.20))
            left = int(width * (index / 26.0 + rng.uniform(-0.012, 0.012)))
            top = skyline_top - building_height
            draw.rectangle(
                [left, top, left + building_width, horizon + 8],
                fill=(*target_rgb, int(rng.uniform(90, 160))),
            )
            if rng.random() > 0.40:
                light_left = left + int(building_width * 0.24)
                light_top = top + int(building_height * 0.22)
                draw.rectangle(
                    [
                        light_left,
                        light_top,
                        light_left + max(2, building_width // 6),
                        light_top + max(2, building_height // 10),
                    ],
                    fill=(173, 205, 185, 185),
                )
        draw.line([0, horizon, width, horizon], fill=(23, 45, 52, 230), width=4)
    elif any(word in location for word in ("仓库", "厂房", "warehouse", "Warehouse")):
        columns = 7
        for column in range(columns):
            left = int(width * 0.06 + column * width * 0.13)
            draw.rectangle(
                [left, int(height * 0.23), left + int(width * 0.085), horizon],
                fill=(*target_rgb, 110),
                outline=(12, 23, 27, 180),
                width=2,
            )
            draw.line(
                [left, int(height * 0.52), left + int(width * 0.085), int(height * 0.52)],
                fill=(184, 202, 185, 80),
                width=2,
            )
        for box in range(9):
            box_width = int(width * rng.uniform(0.03, 0.075))
            box_height = int(height * rng.uniform(0.06, 0.13))
            left = int(rng.uniform(0.02, 0.92) * width)
            top = int(rng.uniform(0.66, 0.86) * height)
            draw.rectangle(
                [left, top, left + box_width, top + box_height],
                fill=(40, 33, 28, 180),
                outline=(148, 141, 111, 90),
                width=1,
            )
    elif any(word in location for word in ("走廊", "通道", "corridor", "Corridor")):
        vanishing = (int(width * 0.56), int(height * 0.47))
        for index in range(9):
            fraction = index / 9.0
            left = int(fraction * width * 0.46)
            right = int(width - fraction * width * 0.46)
            top = int(fraction * height * 0.33)
            bottom = int(height - fraction * height * 0.23)
            draw.rectangle(
                [left, top, right, bottom],
                outline=(*target_rgb, int(48 + index * 12)),
                width=2,
            )
        draw.line(
            [0, int(height * 0.74), vanishing[0], vanishing[1]],
            fill=(185, 197, 174, 60),
            width=2,
        )
        draw.line(
            [width, int(height * 0.74), vanishing[0], vanishing[1]],
            fill=(185, 197, 174, 60),
            width=2,
        )
    else:
        draw.ellipse(
            [-width * 0.25, horizon - height * 0.34, width * 1.10, height * 1.12],
            fill=(13, 32, 38, 95),
            outline=(*target_rgb, 80),
            width=3,
        )

    for _ in range(70):
        left = int(rng.uniform(0.02, 0.98) * width)
        top = int(rng.uniform(0.04, 0.75) * height)
        length = int(rng.uniform(0.018, 0.052) * height)
        slant = int(rng.uniform(1.0, 4.0))
        draw.line(
            [left, top, left + slant, top + length],
            fill=(151, 189, 193, int(rng.uniform(35, 95))),
            width=1,
        )
    composed = Image.alpha_composite(
        Image.fromarray(np.uint8(np.clip(canvas * 255.0, 0, 255))).convert("RGBA"),
        overlay,
    )
    return np.asarray(composed.convert("RGB"), dtype=np.float64) / 255.0


def _draw_character(
    canvas: np.ndarray,
    shot: dict[str, Any],
    palette: dict[str, list[int]],
    style_config: dict[str, Any],
    shot_seed: int,
    has_character_reference: bool,
) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    height, width = canvas.shape[:2]
    profile = SHOT_PROFILES.get(
        shot.get("sizes") or "", SHOT_PROFILES["中景"]
    )
    jitter_rng = np.random.RandomState(shot_seed ^ 0xA5A5A5A5)
    center_x = float(np.clip(0.50 + jitter_rng.uniform(-0.055, 0.055), 0.36, 0.64))
    character_height = float(profile["height"]) * height
    character_width = float(profile["width"]) * width
    top = float(profile["y"]) * height
    left = center_x * width - character_width / 2.0
    right = left + character_width
    bottom = min(height + character_height * 0.10, top + character_height)
    bbox = (
        left / width,
        top / height,
        (right - left) / width,
        (bottom - top) / height,
    )

    scale = 2
    overlay = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    skin = tuple(palette["skin"]) + (255,)
    hair = tuple(palette["hair"]) + (255,)
    cloth = tuple(palette["cloth"]) + (255,)
    cloth_dark = tuple(max(0, int(value * 0.58)) for value in palette["cloth"]) + (255,)
    accent = tuple(palette["accent"]) + (240,)
    rim = tuple(int(value) for value in style_config["target_rgb"]) + (150,)

    def scaled(values: tuple[float, float]) -> tuple[int, int]:
        return (int(round(values[0] * scale)), int(round(values[1] * scale)))

    shoulder_y = top + character_height * (0.30 if not profile["full_body"] else 0.25)
    shadow_box = [
        scaled((left - character_width * 0.12, bottom - character_height * 0.045)),
        scaled((right + character_width * 0.12, bottom + character_height * 0.05)),
    ]
    draw.ellipse(shadow_box, fill=(3, 8, 10, 102))
    shoulder_left = left + character_width * 0.10
    shoulder_right = right - character_width * 0.10
    draw.polygon(
        [
            scaled((center_x * width - character_width * 0.12, shoulder_y)),
            scaled((shoulder_left, bottom)),
            scaled((shoulder_right, bottom)),
            scaled((center_x * width + character_width * 0.12, shoulder_y)),
        ],
        fill=cloth,
    )
    draw.rectangle(
        [
            scaled((center_x * width - character_width * 0.12, shoulder_y)),
            scaled((center_x * width + character_width * 0.12, bottom)),
        ],
        fill=cloth,
    )

    if profile["full_body"]:
        leg_center = center_x * width
        draw.polygon(
            [
                scaled((leg_center - character_width * 0.16, bottom - character_height * 0.18)),
                scaled((leg_center - character_width * 0.02, bottom)),
                scaled((leg_center - character_width * 0.12, bottom)),
                scaled((leg_center - character_width * 0.25, bottom - character_height * 0.18)),
            ],
            fill=cloth_dark,
        )
        draw.polygon(
            [
                scaled((leg_center + character_width * 0.02, bottom)),
                scaled((leg_center + character_width * 0.16, bottom - character_height * 0.18)),
                scaled((leg_center + character_width * 0.25, bottom - character_height * 0.18)),
                scaled((leg_center + character_width * 0.12, bottom)),
            ],
            fill=cloth_dark,
        )

    neck_top = top + character_height * 0.215
    neck_bottom = top + character_height * 0.30
    draw.rectangle(
        [
            scaled((center_x * width - character_width * 0.055, neck_top)),
            scaled((center_x * width + character_width * 0.055, neck_bottom)),
        ],
        fill=skin,
    )
    head_width = character_width * (0.34 if not profile["full_body"] else 0.30)
    head_height = character_height * (0.28 if not profile["full_body"] else 0.22)
    head_left = center_x * width - head_width / 2.0
    head_top = top + character_height * 0.045
    draw.ellipse(
        [scaled((head_left, head_top)), scaled((head_left + head_width, head_top + head_height))],
        fill=skin,
        outline=rim,
        width=max(1, scale),
    )
    draw.ellipse(
        [
            scaled((head_left - head_width * 0.08, head_top - head_height * 0.10)),
            scaled((head_left + head_width * 1.08, head_top + head_height * 0.54)),
        ],
        fill=hair,
    )
    draw.pieslice(
        [
            scaled((head_left, head_top)),
            scaled((head_left + head_width, head_top + head_height)),
        ],
        start=176,
        end=364,
        fill=skin,
    )
    eye_y = head_top + head_height * 0.52
    eye_dx = head_width * 0.18
    for eye_x in (center_x * width - eye_dx, center_x * width + eye_dx):
        draw.ellipse(
            [
                scaled((eye_x - head_width * 0.045, eye_y)),
                scaled((eye_x + head_width * 0.045, eye_y + head_height * 0.055)),
            ],
            fill=(12, 18, 19, 255),
        )
    draw.line(
        [
            scaled((center_x * width - head_width * 0.12, head_top + head_height * 0.76)),
            scaled((center_x * width + head_width * 0.10, head_top + head_height * 0.76)),
        ],
        fill=(74, 42, 40, 210),
        width=max(1, scale),
    )
    lapel_left = center_x * width - character_width * 0.12
    draw.line(
        [
            scaled((lapel_left, shoulder_y)),
            scaled((center_x * width, bottom - character_height * 0.15)),
        ],
        fill=accent,
        width=max(2, scale * 2),
    )
    draw.line(
        [
            scaled((center_x * width + character_width * 0.12, shoulder_y)),
            scaled((center_x * width, bottom - character_height * 0.15)),
        ],
        fill=accent,
        width=max(2, scale * 2),
    )
    if not has_character_reference:
        draw.line(
            [
                scaled((left - character_width * 0.04, bottom)),
                scaled((left + character_width * 0.18, top + character_height * 0.07)),
            ],
            fill=(235, 115, 74, 165),
            width=max(2, scale * 2),
        )

    downsampled = overlay.resize(
        (width, height), resample=Image.Resampling.LANCZOS
    )
    composed = Image.alpha_composite(
        Image.fromarray(np.uint8(np.clip(canvas * 255.0, 0, 255))).convert("RGBA"),
        downsampled,
    )
    return np.asarray(composed.convert("RGB"), dtype=np.float64) / 255.0, bbox


def decode_latent(
    latent: np.ndarray,
    shot: dict[str, Any],
    condition_vector: list[float],
    scene_reference: Image.Image,
    character_reference: Image.Image | None,
    style_reference: Image.Image,
    config: dict[str, Any],
    shot_seed: int,
) -> dict[str, Any]:
    width, height = int(config["resolution"][0]), int(config["resolution"][1])
    style_config = config["style"]
    scene_graded = _grade_scene(scene_reference, style_reference, style_config)
    base = np.asarray(
        Image.fromarray(np.uint8(np.clip(scene_graded * 255.0, 0, 255))).resize(
            (width, height), resample=Image.Resampling.BICUBIC
        ),
        dtype=np.float64,
    ) / 255.0
    base = _draw_environment(base, shot, style_config, np.random.RandomState(shot_seed ^ 0x1234567))

    latent_pixels = _upsample_latent(latent, width, height)
    channel_zero = latent_pixels[..., 0]
    channel_one = latent_pixels[..., 1]
    channel_two = latent_pixels[..., 2]
    texture = np.stack([channel_zero, channel_one, channel_two], axis=-1)
    texture = np.tanh(texture * 0.55)
    texture_rgb = np.stack(
        [
            texture[..., 0] * 0.08,
            texture[..., 1] * 0.07,
            texture[..., 2] * 0.06,
        ],
        axis=-1,
    )
    fog = (np.tanh(latent_pixels[..., 3] * 0.8) + 1.0) * 0.5
    target_rgb = (
        np.asarray(style_config["target_rgb"], dtype=np.float64) / 255.0
    )
    base = np.clip(base + texture_rgb + target_rgb * (fog[..., None] - 0.5) * 0.035, 0.0, 1.0)

    palette = _character_palette(
        character_reference,
        shot.get("character") or "无名主体",
        scene_reference,
    )
    base, character_bbox = _draw_character(
        base,
        shot,
        palette,
        style_config,
        shot_seed,
        character_reference is not None,
    )
    vignette = _vignette(width, height)
    base *= vignette[..., None]
    raw = Image.fromarray(
        np.uint8(np.clip(np.round(base * 255.0), 0, 255))
    ).convert("RGB")
    return {
        "raw_image": raw,
        "character_bbox": [round(float(value), 6) for value in character_bbox],
        "character_palette": palette,
        "latent_shape": list(latent.shape),
        "decoder": {
            "kind": "deterministic-latent-procedural-v1",
            "resolution": [width, height],
            "raw_pixel_sha256": image_pixel_sha256(raw),
        },
    }


def _vignette(width: int, height: int) -> np.ndarray:
    y, x = np.mgrid[0:height, 0:width]
    normalized_x = (x - width / 2.0) / (width / 2.0)
    normalized_y = (y - height / 2.0) / (height / 2.0)
    radius = np.sqrt(normalized_x**2 + normalized_y**2)
    return np.clip(1.0 - 0.20 * np.maximum(radius - 0.35, 0.0) ** 1.3, 0.68, 1.0)


def generate_raw_frame(
    shot: dict[str, Any],
    condition: dict[str, Any],
    scene_reference: Image.Image,
    character_reference: Image.Image | None,
    style_reference: Image.Image,
    config: dict[str, Any],
    task_seed: int,
) -> dict[str, Any]:
    version = str(config["version"])
    shot_seed = derived_shot_seed(
        task_seed, shot["ordinal"], shot["shot_number"], version
    )
    latent, step_logs = _run_latent_steps(
        condition["condition_vector"], shot_seed, config["latent"]
    )
    decoded = decode_latent(
        latent,
        shot,
        condition["condition_vector"],
        scene_reference,
        character_reference,
        style_reference,
        config,
        shot_seed,
    )
    return {
        "shot_seed": shot_seed,
        "latent_sha256": _sha_float_array(latent),
        "steps": step_logs,
        "raw_image": decoded["raw_image"],
        "character_bbox": decoded["character_bbox"],
        "character_palette": decoded["character_palette"],
        "decoder": decoded["decoder"],
        "latent_shape": decoded["latent_shape"],
        "condition_sha256": condition["tensor_sha256"],
        "generation_signature": hashlib.sha256(
            canonical_json(
                {
                    "seed": shot_seed,
                    "condition": condition["tensor_sha256"],
                    "config": config["version"],
                }
            ).encode("utf-8")
        ).hexdigest(),
    }
