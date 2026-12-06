from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import cv2
import numpy as np

from .io_utils import (
    bbox_dict,
    frame_sort_key,
    load_json,
    save_gray_image,
    save_json,
    save_mask_image,
)


REGION_COLORS = [
    (52, 211, 153),
    (251, 191, 36),
    (248, 113, 113),
    (148, 163, 184),
]


def _smooth_noise(rng: np.random.Generator, shape: Tuple[int, int], sigma: float) -> np.ndarray:
    raw = rng.normal(0.0, 1.0, shape).astype(np.float32)
    return cv2.GaussianBlur(raw, (0, 0), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REFLECT)


def _draw_lamp(scene: np.ndarray, cx: float, cy: float, glow_sigma: float, intensity: float) -> None:
    height, width = scene.shape
    yy, xx = np.mgrid[0:height, 0:width]
    rr2 = (xx - cx) ** 2 + (yy - cy) ** 2
    glow = intensity * np.exp(-rr2 / (2.0 * glow_sigma**2))
    scene += glow.astype(np.float32)
    core = np.zeros_like(scene)
    radius = max(2, int(round(glow_sigma * 0.16)))
    cv2.circle(core, (int(round(cx)), int(round(cy))), radius, (1.0,), -1, lineType=cv2.LINE_AA)
    scene += core


def _draw_facade(
    scene: np.ndarray,
    rng: np.random.Generator,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    base: float,
    window_probability: float,
) -> None:
    cv2.rectangle(scene, (x0, y0), (x1, y1), (base,), -1)
    texture = _smooth_noise(rng, (max(2, y1 - y0), max(2, x1 - x0)), 1.0)
    texture = cv2.resize(texture, (max(1, x1 - x0), max(1, y1 - y0)), interpolation=cv2.INTER_LINEAR)
    scene[y0:y1, x0:x1] += texture * 0.035
    for wy in range(y0 + 10, y1 - 14, 24):
        for wx in range(x0 + 12, x1 - 18, 28):
            if rng.random() < window_probability:
                brightness = float(rng.uniform(0.10, 0.47))
                cv2.rectangle(scene, (wx, wy), (wx + 14, wy + 13), (brightness,), -1)
                cv2.rectangle(scene, (wx, wy), (wx + 14, wy + 13), (0.14,), 1)


def create_reference_scene(
    width: int,
    height: int,
    seed: int,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Create the common, unnoised reference scene and its ground-truth layout."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    scene = np.zeros((height, width), dtype=np.float32)

    sky_gradient = 0.025 + 0.075 * (1.0 - yy / max(height - 1, 1))
    scene += sky_gradient
    scene += 0.006 * _smooth_noise(rng, (height, width), 9.0)

    road_top = int(height * 0.49)
    road = 0.085 + 0.025 * np.clip((yy - road_top) / max(1, height - road_top), 0, 1)
    scene[road_top:] = np.maximum(scene[road_top:], road[road_top:])
    for xline in range(20, width, int(width * 0.105)):
        cv2.line(scene, (xline, road_top + 18), (xline - int(width * 0.02), height - 4), (0.25,), 2)
    cv2.line(scene, (0, road_top + int(height * 0.19)), (width - 1, road_top + int(height * 0.19)), (0.31,), 2)

    left_building = (int(width * 0.015), int(height * 0.07), int(width * 0.35), int(height * 0.57))
    right_building = (int(width * 0.73), int(height * 0.05), int(width * 0.985), int(height * 0.57))
    _draw_facade(
        scene, rng,
        left_building[0], left_building[1], left_building[2], left_building[3],
        base=0.13, window_probability=0.42,
    )
    _draw_facade(
        scene, rng,
        right_building[0], right_building[1], right_building[2], right_building[3],
        base=0.11, window_probability=0.34,
    )

    mid_left = (int(width * 0.19), int(height * 0.37), int(width * 0.51), int(height * 0.58))
    _draw_facade(
        scene, rng,
        mid_left[0], mid_left[1], mid_left[2], mid_left[3],
        base=0.08, window_probability=0.28,
    )

    cv2.rectangle(
        scene,
        (int(width * 0.39), int(height * 0.22)),
        (int(width * 0.57), int(height * 0.57)),
        (0.07,),
        -1,
    )
    for row in range(int(height * 0.25), int(height * 0.55), 24):
        cv2.line(scene, (int(width * 0.40), row), (int(width * 0.56), row), (0.16,), 1)

    lamp_specs = [
        {
            "id": "L1",
            "center": [width * 0.255, height * 0.255],
            "glow_sigma": max(10.0, width * 0.058),
            "halo_radius": max(18.0, width * 0.105),
            "intensity": 1.28,
        },
        {
            "id": "L2",
            "center": [width * 0.65, height * 0.285],
            "glow_sigma": max(9.0, width * 0.050),
            "halo_radius": max(16.0, width * 0.090),
            "intensity": 1.18,
        },
    ]
    for lamp in lamp_specs:
        _draw_lamp(scene, lamp["center"][0], lamp["center"][1], lamp["glow_sigma"], lamp["intensity"])
        pole_x = int(lamp["center"][0]) + 3
        cv2.line(scene, (pole_x, int(lamp["center"][1])), (pole_x, int(height * 0.57)), (0.16,), 3)

    alley_x0 = int(width * 0.75)
    alley_x1 = int(width * 0.999)
    alley_y0 = int(height * 0.333)
    alley_y1 = int(height * 0.833)
    alley_patch = scene[alley_y0:alley_y1, alley_x0:alley_x1]
    alley_texture = _smooth_noise(rng, alley_patch.shape, 1.4)
    alley_texture = cv2.resize(
        alley_texture, (alley_patch.shape[1], alley_patch.shape[0]), interpolation=cv2.INTER_LINEAR
    )
    alley_patch[:] = 0.032 + 0.020 * (alley_texture + 3.0) * 0.25
    for row in range(alley_y0 + 12, alley_y1 - 5, 31):
        cv2.line(
            scene,
            (alley_x0 + 7, row),
            (alley_x1 - 8, row + int(rng.integers(-3, 4))),
            (0.065,),
            1,
            lineType=cv2.LINE_AA,
        )
    for col in range(alley_x0 + 14, alley_x1 - 8, 37):
        cv2.line(scene, (col, alley_y0 + 6), (col, alley_y1 - 4), (0.052,), 1, lineType=cv2.LINE_AA)

    deep_y0 = int(height * 0.50)
    deep_patch = scene[deep_y0:alley_y1, alley_x0:alley_x1]
    deep_texture = _smooth_noise(rng, deep_patch.shape, 1.0)
    deep_patch[:] = (
        0.006
        + 0.24 * (deep_patch - float(deep_patch.mean()))
        + 0.0018 * deep_texture
    )

    shadow_x1 = int(width * 0.115)
    scene[int(height * 0.34):int(height * 0.79), :shadow_x1] *= 0.48
    scene[int(height * 0.70):int(height * 0.79), :shadow_x1] += 0.012

    cv2.rectangle(
        scene,
        (int(width * 0.53), int(height * 0.40)),
        (int(width * 0.67), int(height * 0.55)),
        (0.055,),
        -1,
    )
    text_layer = np.zeros((height, width), dtype=np.uint8)
    cv2.putText(
        text_layer, "24H", (int(width * 0.548), int(height * 0.485)),
        cv2.FONT_HERSHEY_SIMPLEX, max(0.35, width / 1400.0), 180, 1, cv2.LINE_AA,
    )
    scene += text_layer.astype(np.float32) / 255.0 * 0.12

    scene += 0.004 * _smooth_noise(rng, (height, width), 0.7)
    scene = np.clip(scene, 0.0, 1.0).astype(np.float32)

    lamp_truth = []
    for lamp in lamp_specs:
        cx, cy = lamp["center"]
        radius = float(lamp["halo_radius"])
        bbox = bbox_dict(
            max(0, int(cx - radius)),
            max(0, int(cy - radius)),
            min(width, int(cx + radius)) - max(0, int(cx - radius)),
            min(height, int(cy + radius)) - max(0, int(cy - radius)),
        )
        lamp_truth.append(
            {
                "id": lamp["id"],
                "center": [float(cx), float(cy)],
                "glow_sigma": float(lamp["glow_sigma"]),
                "halo_radius": radius,
                "bbox": bbox,
            }
        )

    layout = {
        "lamps": lamp_truth,
        "alley_bbox": bbox_dict(alley_x0, alley_y0, alley_x1 - alley_x0, alley_y1 - alley_y0),
        "deep_alley_bbox": bbox_dict(
            alley_x0, deep_y0, alley_x1 - alley_x0, alley_y1 - deep_y0
        ),
        "shadow_bbox": bbox_dict(0, int(height * 0.34), shadow_x1, int(height * 0.79) - int(height * 0.34)),
        "road_top": road_top,
    }
    return scene, layout


def _build_homography(
    rng: np.random.Generator,
    width: int,
    height: int,
    frame_index: int,
) -> np.ndarray:
    if frame_index == 0:
        return np.eye(3, dtype=np.float64)
    angle = float(rng.uniform(-0.0035, 0.0035))
    tx = float(rng.uniform(-0.012, 0.012) * width)
    ty = float(rng.uniform(-0.010, 0.010) * height)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    affine = np.array(
        [
            [cos_a, -sin_a, tx + width * 0.5 - cos_a * width * 0.5 + sin_a * height * 0.5],
            [sin_a, cos_a, ty + height * 0.5 - sin_a * width * 0.5 - cos_a * height * 0.5],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    homography = affine.copy()
    homography[2, 0] = float(rng.uniform(-1.8e-5, 1.8e-5))
    homography[2, 1] = float(rng.uniform(-1.8e-5, 1.8e-5))
    homography /= homography[2, 2]
    return homography


def _motion_kernel(length: int, angle_rad: float) -> np.ndarray:
    if length <= 1:
        return np.ones((1, 1), dtype=np.float32)
    size = length if length % 2 == 1 else length + 1
    kernel = np.zeros((size, size), dtype=np.float32)
    center = size // 2
    half = (length - 1) / 2.0
    for index in range(length):
        t = -half + index
        x = int(round(center + t * math.cos(angle_rad)))
        y = int(round(center + t * math.sin(angle_rad)))
        if 0 <= x < size and 0 <= y < size:
            kernel[y, x] += 1.0
    if kernel.sum() <= 0:
        kernel[center, center] = 1.0
    return kernel / kernel.sum()


def _foreground_layer(
    width: int,
    height: int,
    frame_index: int,
    frame_count: int,
) -> Tuple[np.ndarray, np.ndarray, Dict[str, int]]:
    layer = np.zeros((height, width), dtype=np.float32)
    mask = np.zeros((height, width), dtype=np.uint8)
    object_width = int(width * 0.155)
    object_height = int(height * 0.105)
    usable = max(1, width - object_width - int(width * 0.12))
    progress = 0.0 if frame_count <= 1 else frame_index / float(frame_count - 1)
    x0 = int(width * 0.10 + usable * (0.12 + 0.72 * progress))
    if frame_index % 3 == 2:
        x0 = int(width * 0.12 + usable * (0.78 - 0.52 * progress))
    y0 = int(height * 0.555)
    x1, y1 = x0 + object_width, y0 + object_height
    cv2.rectangle(layer, (x0, y0), (x1, y1), (0.037,), -1)
    cv2.rectangle(layer, (x0 + 6, y0 + 8), (x1 - 6, y1 - 11), (0.06,), -1)
    cv2.circle(layer, (x0 + 10, y1 - 8), max(3, int(width * 0.008)), (0.42,), -1)
    cv2.circle(layer, (x1 - 10, y1 - 8), max(3, int(width * 0.008)), (0.48,), -1)
    cv2.rectangle(mask, (max(0, x0 - 2), max(0, y0 - 2)), (min(width - 1, x1 + 2), min(height - 1, y1 + 2)), 255, -1)
    return layer, mask, bbox_dict(max(0, x0 - 2), max(0, y0 - 2), x1 - x0 + 4, y1 - y0 + 4)


def _exposure_spec(frame_index: int) -> Dict[str, float]:
    pattern = [
        (20.0, 800, 1.30, 1.00),
        (7.0, 1600, 1.55, 0.48),
        (34.0, 400, 1.05, 1.72),
        (12.0, 1200, 1.40, 0.70),
        (48.0, 640, 1.00, 2.05),
        (8.0, 2000, 1.60, 0.42),
        (26.0, 900, 1.22, 1.34),
        (16.0, 1100, 1.45, 0.86),
    ]
    shutter_ms, iso, gain, scale = pattern[frame_index % len(pattern)]
    return {
        "shutter_ms": float(shutter_ms),
        "iso": float(iso),
        "gain": float(gain),
        "relative_scale": float(scale),
        "ev": float(math.log2(max(scale, 1e-4))),
    }


def _blur_spec(frame_index: int) -> Dict[str, Any]:
    lengths = [1, 5, 7, 3, 9, 11, 5, 3]
    angles = [0.0, 2.7, 1.9, 0.4, 2.2, 2.9, 1.2, 0.8]
    length = lengths[frame_index % len(lengths)]
    angle = angles[frame_index % len(angles)]
    kernel = _motion_kernel(length, angle)
    return {
        "length": int(length),
        "angle_rad": float(angle),
        "kernel": [[float(v) for v in row] for row in kernel],
    }


def _resize_kernel(kernel: np.ndarray, width: int, height: int) -> np.ndarray:
    base_width, base_height = 640, 480
    length = max(1, int(round(kernel.shape[0] * max(width / base_width, height / base_height))))
    if length == kernel.shape[0]:
        return kernel
    resized = cv2.resize(kernel, (length, length), interpolation=cv2.INTER_LINEAR)
    total = float(resized.sum())
    return resized / total if total > 0 else np.ones((1, 1), dtype=np.float32)


def _apply_blur(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    if kernel.shape[0] <= 1:
        return image
    return cv2.filter2D(image, -1, kernel, borderType=cv2.BORDER_REFLECT)


def _warp_float(image: np.ndarray, matrix: np.ndarray, width: int, height: int) -> np.ndarray:
    return cv2.warpPerspective(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )


def _region_annotation(
    luma_scene: np.ndarray,
    contrast_scene: np.ndarray,
    width: int,
    height: int,
    block_size: int,
    layout: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], np.ndarray]:
    """Derive human-readable region labels from the clean, unaveraged scene."""
    rows = int(math.ceil(height / block_size))
    cols = int(math.ceil(width / block_size))
    label_map = np.zeros((height, width), dtype=np.uint8)
    regions: List[Dict[str, Any]] = []
    highpass = contrast_scene - cv2.GaussianBlur(contrast_scene, (0, 0), 4.0)
    for row in range(rows):
        for col in range(cols):
            region_id = f"R{row:02d}{col:02d}"
            x0, y0 = col * block_size, row * block_size
            x1, y1 = min(width, x0 + block_size), min(height, y0 + block_size)
            patch = luma_scene[y0:y1, x0:x1]
            detail = highpass[y0:y1, x0:x1]
            deep_bbox = layout["deep_alley_bbox"]
            alley_bbox = layout["alley_bbox"]
            deep_overlap_x = max(
                0,
                min(x1, deep_bbox["x"] + deep_bbox["width"]) - max(x0, deep_bbox["x"]),
            )
            deep_overlap_y = max(
                0,
                min(y1, deep_bbox["y"] + deep_bbox["height"]) - max(y0, deep_bbox["y"]),
            )
            alley_overlap_x = max(
                0,
                min(x1, alley_bbox["x"] + alley_bbox["width"]) - max(x0, alley_bbox["x"]),
            )
            alley_overlap_y = max(
                0,
                min(y1, alley_bbox["y"] + alley_bbox["height"]) - max(y0, alley_bbox["y"]),
            )
            deep_coverage = (deep_overlap_x * deep_overlap_y) / max(1, (x1 - x0) * (y1 - y0))
            alley_coverage = (alley_overlap_x * alley_overlap_y) / max(1, (x1 - x0) * (y1 - y0))
            contrast = float(np.percentile(np.abs(detail), 90))
            mean_luma = float(patch.mean())
            dark_fraction = float(np.mean(patch < 0.19))
            lamp_illumination = np.zeros_like(patch, dtype=bool)
            halo_overlap = 0
            for lamp in layout["lamps"]:
                bbox = lamp["bbox"]
                ix0 = max(x0, bbox["x"])
                iy0 = max(y0, bbox["y"])
                ix1 = min(x1, bbox["x"] + bbox["width"])
                iy1 = min(y1, bbox["y"] + bbox["height"])
                if ix0 < ix1 and iy0 < iy1:
                    halo_overlap += 1
                    cy, cx = np.ogrid[iy0:iy1, ix0:ix1]
                    distance = np.sqrt((cx - lamp["center"][0]) ** 2 + (cy - lamp["center"][1]) ** 2)
                    local_rows = slice(iy0 - y0, iy1 - y0)
                    local_cols = slice(ix0 - x0, ix1 - x0)
                    lamp_illumination[local_rows, local_cols] |= distance <= lamp["halo_radius"]
            is_dark = bool(mean_luma < 0.19 and dark_fraction >= 0.45)
            if deep_coverage >= 0.45:
                level = "unidentifiable"
                is_dark = True
            elif alley_coverage >= 0.45:
                level = "critical"
                is_dark = True
            else:
                level = "identifiable"
            level_code = {"unidentifiable": 0, "critical": 1, "identifiable": 2}[level]
            label_map[y0:y1, x0:x1] = level_code
            regions.append(
                {
                    "id": region_id,
                    "row": row,
                    "col": col,
                    "bbox": bbox_dict(x0, y0, x1 - x0, y1 - y0),
                    "is_dark": is_dark,
                    "level": level,
                    "clean_mean_luma": round(mean_luma, 6),
                    "clean_contrast": round(contrast, 6),
                    "dark_fraction": round(dark_fraction, 6),
                    "lamp_halo_overlap": int(halo_overlap),
                    "lamp_illuminated_fraction": round(float(lamp_illumination.mean()), 6),
                    "deep_alley_coverage": round(float(deep_coverage), 6),
                    "alley_coverage": round(float(alley_coverage), 6),
                }
            )
    return regions, label_map


def _render_frame(
    clean_scene: np.ndarray,
    foreground: np.ndarray,
    foreground_mask: np.ndarray,
    homography_to_reference: np.ndarray,
    exposure: Dict[str, float],
    blur_kernel: np.ndarray,
    frame_index: int,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray]:
    height, width = clean_scene.shape
    rng = np.random.default_rng(seed + 7919 * frame_index + 104729)
    inverse_h = np.linalg.inv(homography_to_reference)
    view = _warp_float(clean_scene, inverse_h, width, height)
    view_object = _warp_float(foreground, inverse_h, width, height)
    view_mask = _warp_float(foreground_mask.astype(np.float32), inverse_h, width, height) > 0.45
    composite = np.where(view_mask, view_object, view)
    composite = _apply_blur(composite, blur_kernel)
    scale = exposure["relative_scale"]
    exposed = 1.0 - np.exp(-np.maximum(composite, 0.0) * scale * 2.45)
    exposed = np.clip(exposed, 0.0, 1.0)

    shot_sigma = np.sqrt(np.maximum(exposed, 0.0) / max(scale, 0.05)) * 0.0105
    read_sigma = 0.0032 + 0.0105 / max(scale, 0.25)
    noise = rng.normal(0.0, 1.0, (height, width)).astype(np.float32)
    noisy = exposed + noise * (read_sigma + shot_sigma)
    noisy = np.clip(noisy, 0.0, 1.0)
    quantized = np.round(noisy * 65535.0).astype(np.uint16)
    return quantized, view_mask


def _write_frame(
    root: Path,
    frame_id: str,
    frame_index: int,
    clean_scene: np.ndarray,
    layout: Dict[str, Any],
    width: int,
    height: int,
    seed: int,
    frame_count: int,
) -> Dict[str, Any]:
    homography = _build_homography(
        np.random.default_rng(seed + 31337 + frame_index * 10007),
        width,
        height,
        frame_index,
    )
    exposure = _exposure_spec(frame_index)
    blur_info = _blur_spec(frame_index)
    kernel = _resize_kernel(np.asarray(blur_info["kernel"], dtype=np.float32), width, height)
    foreground, foreground_mask, foreground_bbox = _foreground_layer(
        width, height, frame_index, frame_count
    )
    image, _ = _render_frame(
        clean_scene,
        foreground,
        foreground_mask,
        homography,
        exposure,
        kernel,
        frame_index,
        seed,
    )
    image_path = root / "images" / f"{frame_id}.png"
    mask_path = root / "truth" / "foreground" / f"{frame_id}.png"
    image_path.parent.mkdir(parents=True, exist_ok=True)
    mask_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(image_path), image)
    cv2.imwrite(str(mask_path), foreground_mask)

    fx = float(width) * 0.92
    fy = float(width) * 0.92
    intrinsics = [
        [fx, 0.0, width * 0.5],
        [0.0, fy, height * 0.5],
        [0.0, 0.0, 1.0],
    ]
    return {
        "id": frame_id,
        "index": frame_index,
        "image": str(image_path.relative_to(root)),
        "exposure": exposure,
        "intrinsics": intrinsics,
        "homography_to_reference": [[float(v) for v in row] for row in homography],
        "homography_ref_to_frame": [[float(v) for v in row] for row in np.linalg.inv(homography)],
        "blur": {
            "length": int(round(kernel.shape[0])),
            "angle_rad": float(blur_info["angle_rad"]),
            "kernel": [[float(v) for v in row] for row in kernel],
        },
        "foreground": {
            "mask": str(mask_path.relative_to(root)),
            "bbox_reference": foreground_bbox,
        },
        "width": width,
        "height": height,
    }


def generate_dataset(
    output_dir: str | Path,
    seed: int = 1042,
    frame_count: int = 7,
    width: int = 640,
    height: int = 480,
    block_size: int = 80,
    append: bool = False,
    extra_frames: int = 0,
) -> Dict[str, Any]:
    if width < 160 or height < 120:
        raise ValueError("width and height must be at least 160x120")
    if block_size < 16:
        raise ValueError("block_size must be at least 16")
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    clean_scene, layout = create_reference_scene(width, height, seed)

    manifest_path = root / "manifest.json"
    if append and manifest_path.exists():
        manifest = load_json(manifest_path)
        old_frames = manifest.get("frames", [])
        old_count = len(old_frames)
        total_count = old_count + extra_frames
        if extra_frames <= 0:
            raise ValueError("Appending requires extra_frames > 0")
    else:
        old_frames = []
        old_count = 0
        total_count = frame_count

    save_gray_image(root / "truth" / "reference_clean.png", clean_scene)
    visibility_scene = np.clip(1.0 - np.exp(-clean_scene * 1.30 * 2.45), 0.0, 1.0)
    save_gray_image(root / "truth" / "reference_visibility.png", visibility_scene)
    regions, label_map = _region_annotation(
        visibility_scene, clean_scene, width, height, block_size, layout
    )
    region_image = np.zeros((height, width, 3), dtype=np.uint8)
    for region_item in regions:
        code = {"unidentifiable": 0, "critical": 1, "identifiable": 2}[region_item["level"]]
        color = REGION_COLORS[code]
        bbox = region_item["bbox"]
        region_image[bbox["y"]:bbox["y"] + bbox["height"], bbox["x"]:bbox["x"] + bbox["width"]] = color
    save_mask_image(root / "truth" / "region_levels.png", label_map)
    cv2.imwrite(str(root / "truth" / "region_levels_color.png"), region_image)

    frames = list(old_frames)
    start_index = old_count if append else 0
    for frame_index in range(start_index, total_count):
        frame_id = f"frame_{frame_index:03d}"
        metadata = _write_frame(
            root,
            frame_id,
            frame_index,
            clean_scene,
            layout,
            width,
            height,
            seed,
            total_count,
        )
        if append:
            frames.append(metadata)
        else:
            frames.append(metadata)
    frames = sorted(frames, key=lambda item: frame_sort_key(item["id"]))
    reference_frame = frames[0]["id"]

    dark_mask = (clean_scene < 0.105) & (clean_scene > 0.0)
    save_mask_image(root / "truth" / "dark_zone_mask.png", dark_mask)
    manifest = {
        "dataset_id": f"night_street_seed_{seed}",
        "seed": int(seed),
        "reference_frame": reference_frame,
        "width": int(width),
        "height": int(height),
        "region_block_size": int(block_size),
        "frames": frames,
        "truth": {
            "reference_clean_image": "truth/reference_clean.png",
            "reference_visibility_image": "truth/reference_visibility.png",
            "dark_zone_mask": "truth/dark_zone_mask.png",
            "region_levels_image": "truth/region_levels.png",
            "region_levels_color_image": "truth/region_levels_color.png",
            "regions": regions,
            "lamps": layout["lamps"],
            "alley_bbox": layout["alley_bbox"],
            "deep_alley_bbox": layout["deep_alley_bbox"],
            "shadow_bbox": layout["shadow_bbox"],
            "foreground_masks": {
                frame["id"]: frame["foreground"]["mask"] for frame in frames
            },
        },
    }
    save_json(manifest_path, manifest)
    return manifest


def append_frame(output_dir: str | Path) -> Dict[str, Any]:
    manifest = load_json(Path(output_dir) / "manifest.json")
    return generate_dataset(
        output_dir,
        seed=int(manifest["seed"]),
        frame_count=len(manifest["frames"]) + 1,
        width=int(manifest["width"]),
        height=int(manifest["height"]),
        block_size=int(manifest.get("region_block_size", 80)),
        append=True,
        extra_frames=1,
    )


def describe_dataset(manifest: Dict[str, Any]) -> str:
    levels: Dict[str, int] = {}
    for region in manifest["truth"]["regions"]:
        levels[region["level"]] = levels.get(region["level"], 0) + 1
    level_text = ", ".join(f"{key}={value}" for key, value in sorted(levels.items()))
    return (
        f"dataset={manifest['dataset_id']} frames={len(manifest['frames'])} "
        f"size={manifest['width']}x{manifest['height']} regions({level_text})"
    )
