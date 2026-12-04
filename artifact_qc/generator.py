from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .io_utils import sha256_file, write_json


DEFAULT_SEED = 20261205
DEFAULT_WIDTH = 900
DEFAULT_HEIGHT = 600


@dataclass(frozen=True)
class ExposureSpec:
    band: str
    label: str
    factor: float
    exposure_time_ms: float
    ev: float
    noise_sigma: float
    over_glare: float


EXPOSURE_SPECS = (
    ExposureSpec("under", "欠曝", 0.50, 18.0, -1.00, 0.006, 0.00),
    ExposureSpec("normal", "正常", 1.00, 36.0, 0.00, 0.010, 0.00),
    ExposureSpec("over", "过曝", 2.05, 74.0, 1.04, 0.012, 0.08),
)


REGION_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "inscription_main",
        "label": "题记A·清晰笔画",
        "kind": "inscription",
        "bbox": [72, 70, 286, 116],
        "clarity_truth": 0.86,
        "synthetic_profile": "clear_inscription",
        "marker_flags": {},
        "expected_discernible": True,
        "expected_primary_factor": "none",
        "expected_over_bands": ["over"],
    },
    {
        "id": "inscription_edge_faded",
        "label": "题记B·磨损边角",
        "kind": "inscription",
        "bbox": [66, 226, 310, 122],
        "clarity_truth": 0.18,
        "synthetic_profile": "faded_inscription",
        "marker_flags": {},
        "expected_discernible": False,
        "expected_primary_factor": "sharpness",
        "expected_over_bands": ["over"],
    },
    {
        "id": "stamp_main",
        "label": "收藏印A·完整印泥",
        "kind": "stamp",
        "bbox": [586, 76, 190, 186],
        "clarity_truth": 0.78,
        "synthetic_profile": "clear_stamp",
        "marker_flags": {},
        "expected_discernible": True,
        "expected_primary_factor": "none",
        "expected_over_bands": ["over"],
    },
    {
        "id": "stamp_edge_faded",
        "label": "收藏印B·边角磨损",
        "kind": "stamp",
        "bbox": [592, 328, 182, 172],
        "clarity_truth": 0.24,
        "synthetic_profile": "faded_stamp",
        "marker_flags": {},
        "expected_discernible": False,
        "expected_primary_factor": "sharpness",
        "expected_over_bands": ["over"],
    },
    {
        "id": "all_dark_marker",
        "label": "全暗标记区",
        "kind": "marker",
        "bbox": [72, 414, 226, 92],
        "clarity_truth": 0.00,
        "synthetic_profile": "all_dark",
        "marker_flags": {"all_dark": True, "local_highlight": False},
        "expected_discernible": False,
        "expected_primary_factor": "exposure",
        "expected_over_bands": ["under", "normal", "over"],
    },
    {
        "id": "local_highlight_marker",
        "label": "局部高光标记区",
        "kind": "marker",
        "bbox": [566, 540, 214, 44],
        "clarity_truth": 0.20,
        "synthetic_profile": "highlight_stamp",
        "marker_flags": {"all_dark": False, "local_highlight": True},
        "expected_discernible": False,
        "expected_primary_factor": "exposure",
        "expected_over_bands": ["over"],
    },
)


def _gaussian_kernel(sigma: float) -> np.ndarray:
    radius = max(1, int(round(3.0 * sigma)))
    coordinates = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(coordinates**2) / (2.0 * sigma**2))
    return kernel / kernel.sum()


def _blur(image: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return image.copy()
    kernel = _gaussian_kernel(sigma)
    radius = len(kernel) // 2
    result = image
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (radius, radius)
        padded = np.pad(result, pad, mode="reflect")
        accumulated = np.zeros_like(result)
        for offset, weight in enumerate(kernel):
            start = offset
            stop = offset + result.shape[axis]
            if axis == 0:
                accumulated += weight * padded[start:stop, :]
            else:
                accumulated += weight * padded[:, start:stop]
        result = accumulated
    return result


def _line_distance(
    yy: np.ndarray,
    xx: np.ndarray,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> np.ndarray:
    dx = x2 - x1
    dy = y2 - y1
    denominator = max(dx * dx + dy * dy, 1e-9)
    projection = ((xx - x1) * dx + (yy - y1) * dy) / denominator
    projection = np.clip(projection, 0.0, 1.0)
    nearest_x = x1 + projection * dx
    nearest_y = y1 + projection * dy
    return np.sqrt((xx - nearest_x) ** 2 + (yy - nearest_y) ** 2)


def _inscription_coverage(
    height: int,
    width: int,
    rng: np.random.Generator,
    profile: str,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    coverage = np.zeros((height, width), dtype=np.float64)
    stroke_count = 9 if profile == "clear_inscription" else 7
    for index in range(stroke_count):
        column = (index + 0.5) / stroke_count
        center_x = width * column
        base_y = height * (0.20 + 0.58 * rng.random())
        length = height * (0.20 + 0.42 * rng.random())
        bend = rng.uniform(-0.17, 0.17) * width
        line_width = 1.7 if profile == "clear_inscription" else 2.2
        segments = (
            (
                center_x - width * 0.018 + bend * 0.12,
                base_y,
                center_x + bend * 0.55,
                base_y + length * 0.55,
            ),
            (
                center_x + bend * 0.55,
                base_y + length * 0.55,
                center_x + width * 0.045 + bend,
                base_y + length,
            ),
        )
        for segment in segments:
            distance = _line_distance(yy, xx, *segment)
            coverage = np.maximum(
                coverage,
                np.exp(-(distance**2) / (2.0 * line_width**2)),
            )
            if profile == "clear_inscription":
                bevel = _line_distance(yy, xx, *segment)
                coverage = np.maximum(
                    coverage,
                    0.36 * np.exp(-(bevel**2) / (2.0 * (line_width * 1.9) ** 2)),
                )
    return np.clip(coverage, 0.0, 1.0)


def _stamp_coverage(
    height: int,
    width: int,
    rng: np.random.Generator,
    profile: str,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    border = max(3.0, min(height, width) * 0.035)
    outer = np.minimum.reduce(
        (
            xx - border,
            (width - 1 - border) - xx,
            yy - border,
            (height - 1 - border) - yy,
        )
    )
    frame = np.where(np.abs(outer) <= 2.8, 1.0, 0.0)
    inner_height = height * 0.62
    inner_width = width * 0.60
    ring_radius = min(inner_height, inner_width) * 0.36
    radial = np.sqrt(
        (xx - width * 0.50) ** 2 + (yy - height * 0.48) ** 2
    )
    ring = np.exp(-((radial - ring_radius) ** 2) / (2.0 * 2.4**2))
    coverage = np.maximum(frame, 0.85 * ring)
    glyph_count = 8 if profile in {"clear_stamp", "highlight_stamp"} else 5
    for index in range(glyph_count):
        center_x = width * (0.28 + 0.44 * rng.random())
        center_y = height * (0.28 + 0.42 * rng.random())
        arm = min(width, height) * (0.08 + 0.08 * rng.random())
        horizontal = np.exp(
            -(((yy - center_y) ** 2) + ((xx - center_x) ** 2 * 0.02))
            / (2.0 * 1.9**2)
        )
        vertical = np.exp(
            -(((xx - center_x) ** 2) + ((yy - center_y) ** 2 * 0.02))
            / (2.0 * 1.9**2)
        )
        region = ((np.abs(xx - center_x) <= arm) & (np.abs(yy - center_y) <= 3.0))
        region |= ((np.abs(yy - center_y) <= arm) & (np.abs(xx - center_x) <= 3.0))
        coverage = np.maximum(coverage, np.where(region, 1.0, 0.0))
        coverage = np.maximum(coverage, 0.55 * np.maximum(horizontal, vertical))
    return np.clip(coverage, 0.0, 1.0)


def _highlight_blob(height: int, width: int) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    center_x = width * 0.58
    center_y = height * 0.48
    sigma_x = max(8.0, width * 0.19)
    sigma_y = max(5.0, height * 0.30)
    return np.exp(
        -(
            ((xx - center_x) ** 2) / (2.0 * sigma_x**2)
            + ((yy - center_y) ** 2) / (2.0 * sigma_y**2)
        )
    )


def _apply_region(
    scene: np.ndarray,
    spec: dict[str, Any],
    rng: np.random.Generator,
) -> None:
    x, y, width, height = spec["bbox"]
    crop = scene[y : y + height, x : x + width]
    profile = spec["synthetic_profile"]

    if profile == "all_dark":
        dark_noise = rng.normal(0.0, 0.0035, crop.shape)
        scene[y : y + height, x : x + width] = np.clip(
            0.011 + dark_noise,
            0.0,
            0.025,
        )
        return

    if profile in {"clear_inscription", "faded_inscription"}:
        coverage = _inscription_coverage(height, width, rng, profile)
        if profile == "clear_inscription":
            ink = 0.13
            strength = 0.93
            crop = crop * (1.0 - strength * coverage) + ink * strength * coverage
            crop = _blur(crop, 0.38)
        else:
            coverage = _blur(coverage, 1.35)
            ink = 0.24
            strength = 0.16
            crop = crop * (1.0 - strength * coverage) + ink * strength * coverage
            crop = _blur(crop, 1.25)
    elif profile in {"clear_stamp", "faded_stamp", "highlight_stamp"}:
        coverage = _stamp_coverage(height, width, rng, profile)
        if profile == "clear_stamp":
            crop = crop * (1.0 - 0.86 * coverage) + 0.15 * 0.86 * coverage
            crop = _blur(crop, 0.45)
        elif profile == "faded_stamp":
            coverage = _blur(coverage, 1.1)
            crop = crop * (1.0 - 0.20 * coverage) + 0.28 * 0.20 * coverage
            crop = _blur(crop, 0.95)
        else:
            crop = crop * (1.0 - 0.58 * coverage) + 0.18 * 0.58 * coverage
            crop = _blur(crop, 0.65)
            glare = _highlight_blob(height, width)
            crop = crop * (1.0 - 0.82 * glare) + 1.30 * 0.82 * glare
            crop = _blur(crop, 2.2)
    else:
        raise ValueError(f"Unknown synthetic profile: {profile}")

    scene[y : y + height, x : x + width] = np.clip(crop, 0.0, 1.0)


def _base_scene(seed: int, height: int, width: int) -> np.ndarray:
    texture_rng = np.random.default_rng([seed, 101])
    yy, xx = np.mgrid[0:height, 0:width]
    broad = (
        0.032 * np.sin(xx / 71.0 + 0.5)
        + 0.025 * np.cos(yy / 53.0 + 1.1)
        + 0.015 * np.sin((xx + yy) / 37.0)
        + 0.012 * np.cos((xx - 2.0 * yy) / 88.0)
    )
    fiber = _blur(texture_rng.normal(0.0, 1.0, (height, width)), 0.8)
    fiber *= 0.018
    grain = texture_rng.normal(0.0, 1.0, (height, width)) * 0.0055
    scene = 0.585 + broad + fiber + grain

    for index, spec in enumerate(REGION_SPECS):
        region_rng = np.random.default_rng([seed, 202 + index])
        _apply_region(scene, spec, region_rng)
    return np.clip(scene, 0.0, 1.0)


def _expose(
    scene: np.ndarray,
    spec: ExposureSpec,
    seed: int,
    band_index: int,
    height: int,
    width: int,
) -> np.ndarray:
    rng = np.random.default_rng([seed, 303 + band_index])
    exposed = scene * spec.factor
    if spec.over_glare:
        exposure_shape = np.mgrid[0:height, 0:width]
        yy = exposure_shape[0]
        xx = exposure_shape[1]
        glare = spec.over_glare * (
            0.55 + 0.45 * np.exp(-(((xx - width * 0.72) ** 2 + (yy - height * 0.25) ** 2) / (2.0 * 245.0**2)))
        )
        exposed = exposed + glare
    shot_noise = rng.normal(0.0, spec.noise_sigma, exposed.shape)
    exposed += shot_noise
    return np.clip(exposed, 0.0, 1.0)


def _manifest(
    seed: int,
    height: int,
    width: int,
    image_paths: dict[str, Path],
    mask_paths: dict[str, Path],
) -> dict[str, Any]:
    exposures = []
    for index, spec in enumerate(EXPOSURE_SPECS):
        image_path = image_paths[spec.band]
        exposures.append(
            {
                "index": index,
                "band": spec.band,
                "label": spec.label,
                "file": image_path.relative_to(image_path.parent.parent).as_posix(),
                "exposure_factor": spec.factor,
                "exposure_time_ms": spec.exposure_time_ms,
                "ev": spec.ev,
                "iso": 200,
                "aperture_f_number": 5.6,
                "noise_sigma": spec.noise_sigma,
                "over_glare": spec.over_glare,
                "sha256": sha256_file(image_path),
            }
        )

    regions = []
    for spec in REGION_SPECS:
        x, y, region_width, region_height = spec["bbox"]
        mask_path = mask_paths[spec["id"]]
        regions.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "kind": spec["kind"],
                "bbox": spec["bbox"],
                "bbox_xywh": {
                    "x": x,
                    "y": y,
                    "width": region_width,
                    "height": region_height,
                },
                "mask_file": mask_path.relative_to(mask_path.parent.parent).as_posix(),
                "mask_sha256": sha256_file(mask_path),
                "clarity_truth": spec["clarity_truth"],
                "synthetic_profile": spec["synthetic_profile"],
                "marker_flags": {
                    "all_dark": bool(spec["marker_flags"].get("all_dark", False)),
                    "local_highlight": bool(
                        spec["marker_flags"].get("local_highlight", False)
                    ),
                },
                "validation_expectation": {
                    "discernible": spec["expected_discernible"],
                    "primary_factor": spec["expected_primary_factor"],
                    "over_bands": spec["expected_over_bands"],
                },
            }
        )

    return {
        "schema_version": "artwork-multiexposure-v1",
        "generator_version": "1.0.0",
        "seed": seed,
        "image_size": {"width": width, "height": height},
        "exposures": exposures,
        "regions": regions,
        "truth_policy": {
            "clarity_truth_range": [0.0, 1.0],
            "decision_threshold_truth": 0.50,
            "construction_reference_exposure_threshold": 0.55,
            "note": "clarity_truth is validation-only and is never consumed by the evaluator",
        },
        "marker_policy": {
            "all_dark_marker": "must always receive an explicit discernibility conclusion",
            "local_highlight_marker": "must always receive an explicit discernibility conclusion",
        },
    }


def generate_session(
    output_dir: Path,
    seed: int = DEFAULT_SEED,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    overwrite: bool = False,
) -> Path:
    minimum_width = max(spec["bbox"][0] + spec["bbox"][2] for spec in REGION_SPECS)
    minimum_height = max(spec["bbox"][1] + spec["bbox"][3] for spec in REGION_SPECS)
    if width < minimum_width or height < minimum_height:
        raise ValueError(
            f"image size must be at least {minimum_width}x{minimum_height} "
            "to contain all fixed region masks"
        )
    if output_dir.exists() and any(output_dir.iterdir()) and not overwrite:
        raise FileExistsError(
            f"{output_dir} already exists and is non-empty; use --overwrite to regenerate"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = output_dir / "images"
    masks_dir = output_dir / "masks"
    images_dir.mkdir(parents=True, exist_ok=True)
    masks_dir.mkdir(parents=True, exist_ok=True)

    scene = _base_scene(seed, height, width)
    image_paths: dict[str, Path] = {}
    for index, spec in enumerate(EXPOSURE_SPECS):
        exposed = _expose(scene, spec, seed, index, height, width)
        pixels = np.rint(exposed * 255.0).astype(np.uint8)
        path = images_dir / f"{spec.band}.png"
        Image.fromarray(pixels, mode="L").save(path, format="PNG", optimize=False)
        image_paths[spec.band] = path

    mask_paths: dict[str, Path] = {}
    for spec in REGION_SPECS:
        x, y, region_width, region_height = spec["bbox"]
        mask = np.zeros((height, width), dtype=np.uint8)
        mask[y : y + region_height, x : x + region_width] = 255
        path = masks_dir / f"{spec['id']}.png"
        Image.fromarray(mask, mode="L").save(path, format="PNG", optimize=False)
        mask_paths[spec["id"]] = path

    manifest = _manifest(seed, height, width, image_paths, mask_paths)
    write_json(output_dir / "manifest.json", manifest)
    return output_dir
