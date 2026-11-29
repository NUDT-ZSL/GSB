from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .util import normalize_kernel, save_gray_image, sha256_file, write_json


DEFAULT_SEED = 20261129
DEFAULT_SHAPE = (512, 512)


def gaussian_kernel(size: int, sigma: float) -> np.ndarray:
    size = int(size)
    if size % 2 == 0:
        size += 1
    radius = size // 2
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    sigma = max(float(sigma), 1e-3)
    kernel = np.exp(-(xx * xx + yy * yy) / (2.0 * sigma * sigma))
    return normalize_kernel(kernel)


def motion_kernel(length: int, angle_deg: float, thickness: float = 0.9) -> np.ndarray:
    """Create an anti-aliased linear motion PSF.

    ``angle_deg`` is measured counter-clockwise from image +x in the displayed
    image, where image +y points down. The stored array uses ``dy = -sin(a)``.
    """
    length = max(int(length), 3)
    extent = int(math.ceil(length + 4.0 * max(thickness, 0.5)))
    extent = extent if extent % 2 == 1 else extent + 1
    radius = extent // 2
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    theta = math.radians(float(angle_deg))
    dx = math.cos(theta)
    dy = -math.sin(theta)
    along = xx * dx + yy * dy
    across = -xx * dy + yy * dx
    half_length = (length - 1.0) / 2.0
    along_distance = np.maximum(np.abs(along) - half_length, 0.0)
    thickness = max(float(thickness), 0.35)
    kernel = np.exp(-0.5 * (along_distance * along_distance + across * across) / (thickness * thickness))
    return normalize_kernel(kernel)


def _disk(canvas: np.ndarray, cy: int, cx: int, radius: float, value: float) -> None:
    h, w = canvas.shape
    yy, xx = np.ogrid[:h, :w]
    mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
    canvas[mask] = value


def _rectangle(canvas: np.ndarray, x0: int, y0: int, x1: int, y1: int, value: float) -> None:
    canvas[max(0, y0) : min(canvas.shape[0], y1), max(0, x0) : min(canvas.shape[1], x1)] = value


def build_target(
    shape: tuple[int, int] = DEFAULT_SHAPE,
) -> tuple[np.ndarray, list[dict[str, Any]], list[dict[str, Any]]]:
    h, w = shape
    image = np.full(shape, 0.035, dtype=np.float64)
    regions: list[dict[str, Any]] = []

    # Left column: flat plate, checkerboard and line pairs.
    flat_box = [40, 56, 240, 184]
    _rectangle(image, *flat_box, 0.56)
    _rectangle(image, 52, 68, 228, 172, 0.56)
    regions.append(_region("R_FLAT", "flat_field", flat_box, "flat", False))

    checker_box = [40, 208, 240, 336]
    cell = 10
    for y in range(checker_box[1], checker_box[3], cell):
        for x in range(checker_box[0], checker_box[2], cell):
            parity = ((x - checker_box[0]) // cell + (y - checker_box[1]) // cell) % 2
            _rectangle(image, x, y, min(x + cell, checker_box[2]), min(y + cell, checker_box[3]), 0.18 + 0.70 * parity)
    regions.append(_region("R_CHECKER", "checkerboard", checker_box, "texture", True))

    lines_box = [40, 360, 240, 488]
    _rectangle(image, *lines_box, 0.08)
    x = lines_box[0] + 10
    period = 14
    index = 0
    while x < lines_box[2] - 8:
        width = 2 + (index % 3)
        _rectangle(image, x, lines_box[1] + 8, min(x + width, lines_box[2] - 4), lines_box[3] - 8, 0.88)
        x += period
        index += 1
    regions.append(_region("R_LINES", "line_pairs", lines_box, "texture", True))

    # Right column: stepped/slanted edges, radial star and corner fiducials.
    edge_box = [272, 56, 472, 184]
    _rectangle(image, *edge_box, 0.08)
    _rectangle(image, 292, 72, 432, 166, 0.86)
    # Slanted high-contrast edge.
    yy, xx = np.mgrid[edge_box[1] : edge_box[3], edge_box[0] : edge_box[2]]
    slant = (xx - edge_box[0]) - 0.55 * (yy - edge_box[1])
    local = image[edge_box[1] : edge_box[3], edge_box[0] : edge_box[2]]
    local[(slant > 88) & (xx > 430)] = 0.91
    regions.append(_region("R_EDGE", "edge_and_slant", edge_box, "edge", True))

    star_box = [272, 208, 472, 336]
    _rectangle(image, *star_box, 0.05)
    center_y = (star_box[1] + star_box[3]) // 2
    center_x = (star_box[0] + star_box[2]) // 2
    yy, xx = np.mgrid[star_box[1] : star_box[3], star_box[0] : star_box[2]]
    theta = np.arctan2(yy - center_y, xx - center_x)
    radius = np.hypot(xx - center_x, yy - center_y)
    wedges = (np.sin(10.0 * theta) >= 0.0) & (radius < 57)
    local = image[star_box[1] : star_box[3], star_box[0] : star_box[2]]
    local[wedges] = 0.90
    _disk(image, center_y, center_x, 4.0, 0.96)
    regions.append(_region("R_STAR", "radial_star", star_box, "texture", True))

    corner_box = [272, 360, 472, 488]
    _rectangle(image, *corner_box, 0.10)
    for cy, cx in ((400, 312), (400, 432), (456, 312), (456, 432)):
        _rectangle(image, cx - 13, cy - 3, cx + 14, cy + 4, 0.92)
        _rectangle(image, cx - 3, cy - 13, cx + 4, cy + 14, 0.92)
    regions.append(_region("R_CORNER", "corner_fiducials", corner_box, "corner", True))

    # Isolated point sources in the dark gutters. These make single-image PSF
    # extraction possible without consulting the sharp reference image.
    fiducials: list[dict[str, Any]] = []
    fiducial_positions = [
        (20, 28),
        (256, 28),
        (492, 28),
        (20, 196),
        (256, 196),
        (492, 196),
        (20, 348),
        (256, 348),
        (492, 348),
        (20, 484),
        (256, 484),
        (492, 484),
    ]
    for index, (cx, cy) in enumerate(fiducial_positions):
        # Sub-pixel disk radius below 0.75 occupies one pixel, so the blurred
        # observation is effectively the PSF itself rather than a disk-PSF mix.
        _disk(image, cy, cx, 0.70, 0.98)
        fiducials.append(
            {
                "id": f"F{index:02d}",
                "x": int(cx),
                "y": int(cy),
                "polarity": "bright",
            }
        )

    return np.clip(image, 0.0, 1.0), regions, fiducials


def _region(
    region_id: str,
    name: str,
    bbox: list[int],
    kind: str,
    kernel_sensitive: bool,
) -> dict[str, Any]:
    return {
        "id": region_id,
        "name": name,
        "bbox": [int(value) for value in bbox],
        "bbox_convention": "x0,y0,x1,y1 (x1/y1 exclusive)",
        "kind": kind,
        "kernel_sensitive": bool(kernel_sensitive),
        "evaluate": True,
        "version": f"{region_id.lower()}-v1",
    }


def _blur_fft(image: np.ndarray, kernel: np.ndarray, boundary: str = "reflect") -> np.ndarray:
    h, w = image.shape
    kh, kw = kernel.shape
    pad_y = kh // 2
    pad_x = kw // 2
    mode = "reflect" if boundary == "reflect" else "edge"
    padded = np.pad(image, ((pad_y, pad_y), (pad_x, pad_x)), mode=mode)
    fh = padded.shape[0] + kh - 1
    fw = padded.shape[1] + kw - 1
    fy = 1 << int(math.ceil(math.log2(fh)))
    fx = 1 << int(math.ceil(math.log2(fw)))
    image_f = np.fft.rfft2(padded, s=(fy, fx))
    kernel_canvas = np.zeros((fy, fx), dtype=np.float64)
    kernel_canvas[:kh, :kw] = kernel
    kernel_canvas = np.roll(
        kernel_canvas, (-(kh // 2), -(kw // 2)), axis=(0, 1)
    )
    kernel_f = np.fft.rfft2(kernel_canvas)
    blurred = np.fft.irfft2(image_f * kernel_f, s=(fy, fx))[:fh, :fw]
    return blurred[pad_y : pad_y + h, pad_x : pad_x + w]


def _kernel_params(
    kernel_type: str,
    kernel: np.ndarray,
    seed: int,
    sigma: float,
    length: int,
    angle_deg: float,
) -> dict[str, Any]:
    seed_offset = int(seed % 10000)
    size = int(max(kernel.shape))
    if kernel_type == "gaussian":
        version = f"kernel-gaussian-s{sigma:.2f}-n{size}-v1-{seed_offset:04d}"
    else:
        version = f"kernel-motion-l{length}-a{angle_deg:.1f}-n{size}-v1-{seed_offset:04d}"
    return {
        "schema_version": "1.0",
        "type": kernel_type,
        "size": size,
        "shape": [int(kernel.shape[0]), int(kernel.shape[1])],
        "sigma": float(sigma) if kernel_type == "gaussian" else None,
        "length": int(length) if kernel_type == "motion" else None,
        "angle_deg": float(angle_deg),
        "thickness": 0.9 if kernel_type == "motion" else None,
        "support_threshold": 0.01,
        "version": version,
        "truth_file": "kernel_truth.npy",
        "design_tolerance": {
            "size_min": 7,
            "size_max": 35,
            "support_area_min": 5,
            "support_area_max": 700,
            "area_ratio_min": 0.35,
            "area_ratio_max": 3.0,
            "similarity_min": 0.58,
            "mse_max": 0.018,
            "angle_tolerance_deg": 7.0,
            "angle_stability_max_deg": 12.0,
        },
    }


def generate_project(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    kernel_type: str = "gaussian",
    noise_level: float = 0.02,
    bit_depth: int = 16,
    inject_saturation: bool = False,
    force: bool = False,
    shape: tuple[int, int] = DEFAULT_SHAPE,
) -> dict[str, Any]:
    kernel_type = kernel_type.lower()
    if kernel_type not in {"gaussian", "motion"}:
        raise ValueError("kernel_type must be 'gaussian' or 'motion'")
    if bit_depth not in {8, 16}:
        raise ValueError("bit_depth must be 8 or 16")
    if noise_level < 0.0:
        raise ValueError("noise_level must be non-negative")

    destination = Path(output_dir)
    if destination.exists() and any(destination.iterdir()) and not force:
        raise FileExistsError(f"Output directory is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(int(seed))
    reference, regions, fiducials = build_target(shape)
    if kernel_type == "gaussian":
        sigma = 2.35
        length = 0
        angle = 0.0
        kernel = gaussian_kernel(21, sigma)
    else:
        sigma = 0.0
        length = 17
        angle = 28.0
        kernel = motion_kernel(length, angle, thickness=0.9)

    convolved = _blur_fft(reference, kernel)
    noise_sigma = float(noise_level)
    observed = convolved + rng.normal(0.0, noise_sigma, size=reference.shape)

    saturation = {"requested": bool(inject_saturation), "pixels": [], "severity": "none"}
    if inject_saturation:
        # Saturate a small patch inside the edge target so only that region is
        # declared indeterminate while the remaining regions continue.
        for y in range(110, 119):
            for x in range(360, 373):
                observed[y, x] = 1.0
                saturation["pixels"].append([int(x), int(y)])
        saturation["severity"] = "moderate"

    observed = np.clip(observed, 0.0, 1.0)
    max_code = (1 << bit_depth) - 1
    observed_codes = np.rint(observed * max_code).astype(np.uint16 if bit_depth == 16 else np.uint8)
    reference_codes = np.rint(reference * max_code).astype(np.uint16 if bit_depth == 16 else np.uint8)
    observed_normalized = observed_codes.astype(np.float64) / max_code

    save_gray_image(destination / "reference.png", reference, bit_depth)
    save_gray_image(destination / "observed.png", observed_normalized, bit_depth)
    np.save(destination / "kernel_truth.npy", kernel.astype(np.float32))

    params = _kernel_params(kernel_type, kernel, seed, sigma, length, angle)
    write_json(destination / "kernel_params.json", params)

    regions_payload = {
        "schema_version": "1.0",
        "image_shape": [int(shape[0]), int(shape[1])],
        "fiducials": fiducials,
        "fiducial_region": "isolated_pinholes",
        "regions": regions,
        "region_dependencies": {
            "kernel": [region["id"] for region in regions if region["kernel_sensitive"]],
            "noise": [region["id"] for region in regions],
        },
        "version": f"annotations-{seed}-v1",
    }
    write_json(destination / "regions.json", regions_payload)

    signal_variance = float(np.var(reference))
    if noise_sigma <= 0.0:
        snr_db = None
    else:
        snr_db = float(20.0 * math.log10(max(math.sqrt(signal_variance), 1e-12) / noise_sigma))
    noise_version = f"noise-n{noise_sigma:.4f}-b{bit_depth}-v1-{int(seed) % 10000:04d}"
    manifest = {
        "schema_version": "1.0",
        "project_id": f"psf-{kernel_type}-{bit_depth}bit-n{noise_sigma:.4f}-{seed}",
        "seed": int(seed),
        "bit_depth": int(bit_depth),
        "images": {
            "reference": "reference.png",
            "observed": "observed.png",
            "reference_sha256": sha256_file(destination / "reference.png"),
            "observed_sha256": sha256_file(destination / "observed.png"),
        },
        "noise": {
            "level": float(noise_sigma),
            "sigma_normalized": float(noise_sigma),
            "sigma_code": float(noise_sigma * max_code),
            "snr_db": snr_db,
            "seed": int(seed) + 17,
            "version": noise_version,
        },
        "kernel": {
            "type": kernel_type,
            "params_file": "kernel_params.json",
            "truth_file": "kernel_truth.npy",
            "version": params["version"],
        },
        "annotations": "regions.json",
        "saturation_injected": saturation,
        "tolerances": {
            "global": {
                "psnr_db_min": 18.5,
                "ssim_min": 0.55,
                "edge_sharpness_min": 0.45,
            },
            "region_overrides": {
                "R_FLAT": {"psnr_db_min": 24.0, "ssim_min": 0.75},
                "R_CHECKER": {
                    "psnr_db_min": 16.0,
                    "ssim_min": 0.70,
                    "edge_sharpness_min": 0.45,
                },
                "R_LINES": {
                    "psnr_db_min": 16.5,
                    "ssim_min": 0.65,
                    "edge_sharpness_min": 0.40,
                },
                "R_EDGE": {
                    "psnr_db_min": 22.0,
                    "ssim_min": 0.55,
                    "edge_sharpness_min": 0.48,
                },
                "R_STAR": {
                    "psnr_db_min": 18.5,
                    "ssim_min": 0.65,
                    "edge_sharpness_min": 0.42,
                },
                "R_CORNER": {
                    "psnr_db_min": 23.0,
                    "ssim_min": 0.57,
                    "edge_sharpness_min": 0.46,
                },
            },
            "kernel": params["design_tolerance"],
        },
    }
    write_json(destination / "manifest.json", manifest)
    return manifest
