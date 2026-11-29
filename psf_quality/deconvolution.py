from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .generator import gaussian_kernel
from .util import normalize_kernel


def _next_power_of_two(value: int) -> int:
    return 1 << int(math.ceil(math.log2(max(int(value), 2))))


def _centered_kernel_fft(
    kernel: np.ndarray, shape: tuple[int, int]
) -> np.ndarray:
    canvas = np.zeros(shape, dtype=np.float64)
    kh, kw = kernel.shape
    canvas[:kh, :kw] = kernel
    canvas = np.roll(canvas, (-(kh // 2), -(kw // 2)), axis=(0, 1))
    return np.fft.rfft2(canvas)


def _gaussian_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    sigma = max(float(sigma), 0.1)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    kernel = gaussian_kernel(2 * radius + 1, sigma)
    h, w = image.shape
    pad_y = radius
    pad_x = radius
    padded = np.pad(image, ((pad_y, pad_y), (pad_x, pad_x)), mode="reflect")
    fh = _next_power_of_two(padded.shape[0] + kernel.shape[0] - 1)
    fw = _next_power_of_two(padded.shape[1] + kernel.shape[1] - 1)
    image_f = np.fft.rfft2(padded, s=(fh, fw))
    kernel_f = _centered_kernel_fft(kernel, (fh, fw))
    full = np.fft.irfft2(image_f * kernel_f, s=(fh, fw))
    return full[pad_y : pad_y + h, pad_x : pad_x + w]


def regularization_parameters(
    observed: np.ndarray,
    support_area: int,
    noise: dict[str, Any],
) -> dict[str, Any]:
    noise_sigma = max(float(noise["level"]), 1e-8)
    signal_variance = max(float(np.var(observed)), 1e-8)
    support_fraction = float(support_area) / float(observed.size)
    base = noise_sigma * noise_sigma / signal_variance
    support_factor = 1.5 * (1.0 + 12.0 * support_fraction)
    lambda_value = float(np.clip(base * support_factor, 1e-7, 0.25))
    return {
        "lambda": lambda_value,
        "noise_sigma": noise_sigma,
        "signal_variance": signal_variance,
        "support_area": int(support_area),
        "support_fraction": support_fraction,
        "support_factor": support_factor,
        "formula": (
            "clip((noise_sigma^2 / observed_variance) * "
            "1.5 * (1 + 12 * support_area / image_area), 1e-7, 0.25)"
        ),
    }


def _regularized_ls_patch(
    observed_patch: np.ndarray,
    kernel: np.ndarray,
    lambda_value: float,
) -> tuple[np.ndarray, dict[str, Any]]:
    h, w = observed_patch.shape
    kh, kw = kernel.shape
    pad_y = kh // 2
    pad_x = kw // 2
    padded = np.pad(
        observed_patch,
        ((pad_y, pad_y), (pad_x, pad_x)),
        mode="reflect" if min(h, w) > 2 else "edge",
    )
    fh = _next_power_of_two(padded.shape[0])
    fw = _next_power_of_two(padded.shape[1])
    observed_f = np.fft.rfft2(padded, s=(fh, fw))
    kernel_f = _centered_kernel_fft(kernel, (fh, fw))
    laplacian = np.array(
        [[0.0, 1.0, 0.0], [1.0, -4.0, 1.0], [0.0, 1.0, 0.0]],
        dtype=np.float64,
    )
    laplacian_f = _centered_kernel_fft(laplacian, (fh, fw))
    denominator = (
        np.abs(kernel_f) ** 2
        + float(lambda_value) * np.abs(laplacian_f) ** 2
        + 1e-12
    )
    restored_f = np.conj(kernel_f) * observed_f / denominator
    restored_full = np.fft.irfft2(restored_f, s=(fh, fw))
    restored = restored_full[pad_y : pad_y + h, pad_x : pad_x + w]
    predicted_f = kernel_f * np.fft.rfft2(restored, s=(fh, fw))
    residual = predicted_f - observed_f
    residual_energy = float(np.linalg.norm(residual))
    observed_energy = max(float(np.linalg.norm(observed_f)), 1e-12)
    return restored, {
        "fft_shape": [fh, fw],
        "relative_residual": residual_energy / observed_energy,
        "absolute_residual_energy": residual_energy,
    }


def _region_window(
    observed: np.ndarray, bbox: list[int], margin: int
) -> tuple[np.ndarray, tuple[int, int, int, int], tuple[int, int, int, int]]:
    h, w = observed.shape
    x0, y0, x1, y1 = bbox
    wx0 = max(0, x0 - margin)
    wy0 = max(0, y0 - margin)
    wx1 = min(w, x1 + margin)
    wy1 = min(h, y1 + margin)
    patch = observed[wy0:wy1, wx0:wx1]
    target = (y0 - wy0, y0 - wy0 + (y1 - y0), x0 - wx0, x0 - wx0 + (x1 - x0))
    return patch, target, (wx0, wy0, wx1, wy1)


def restore_image(
    observed: np.ndarray,
    kernel: np.ndarray,
    regions: Iterable[dict[str, Any]],
    *,
    noise: dict[str, Any],
    support_area: int,
    background_override: np.ndarray | None = None,
) -> dict[str, Any]:
    kernel = normalize_kernel(kernel)
    regularization = regularization_parameters(observed, support_area, noise)
    lambda_value = regularization["lambda"]
    sigma = float(np.clip(1.0 + 22.0 * float(noise["level"]), 1.0, 4.5))
    if background_override is None:
        background = _gaussian_blur(observed, sigma)
        background = np.clip(background, 0.0, 1.0)
        background_source = "computed"
    else:
        background = np.asarray(background_override, dtype=np.float64)
        if background.shape != observed.shape:
            raise ValueError(
                f"Background override shape {background.shape} does not match {observed.shape}"
            )
        background_source = "cached"
    output = background.copy()
    region_outputs: dict[str, np.ndarray] = {}
    region_records: list[dict[str, Any]] = []
    margin = max(kernel.shape[0], kernel.shape[1]) + 8

    for region in regions:
        bbox = list(region["bbox"])
        region_id = str(region["id"])
        x0, y0, x1, y1 = bbox
        if not bool(region.get("kernel_sensitive", True)):
            patch = background[y0:y1, x0:x1].copy()
            record = {
                "region_id": region_id,
                "method": "noise_only_background",
                "solve_count": 0,
                "iteration_count": 0,
                "termination": {"criterion": "not_required_for_flat_or_background"},
                "regularization_lambda": None,
                "denoise_sigma": sigma,
                "bbox": bbox,
                "kernel_sensitive": False,
            }
        else:
            window, target, window_bbox = _region_window(observed, bbox, margin)
            restored_window, solve_info = _regularized_ls_patch(
                window, kernel, lambda_value
            )
            ty0, ty1, tx0, tx1 = target
            patch = np.clip(restored_window[ty0:ty1, tx0:tx1], 0.0, 1.0)
            record = {
                "region_id": region_id,
                "method": "fft_regularized_least_squares",
                "solve_count": 1,
                "iteration_count": 0,
                "termination": {
                    "criterion": "closed_form_solution",
                    "relative_residual": solve_info["relative_residual"],
                },
                "regularization_lambda": lambda_value,
                "denoise_sigma": None,
                "bbox": bbox,
                "local_window_bbox": list(window_bbox),
                "fft_shape": solve_info["fft_shape"],
                "kernel_sensitive": True,
            }
        output[y0:y1, x0:x1] = patch
        region_outputs[region_id] = patch
        region_records.append(record)

    return {
        "restored": np.clip(output, 0.0, 1.0),
        "background": background,
        "region_outputs": region_outputs,
        "region_records": region_records,
        "regularization": regularization,
        "solver_record": {
            "method": "fft_regularized_least_squares",
            "solve_count_total": int(
                sum(int(record["solve_count"]) for record in region_records)
            ),
            "iteration_count_total": int(
                sum(int(record["iteration_count"]) for record in region_records)
            ),
            "termination_criterion": "closed_form_normal_equation",
            "regularization_lambda": lambda_value,
            "regularization": regularization,
            "background_denoise_sigma": sigma,
            "background_source": background_source,
            "region_records": region_records,
        },
    }


def compose_from_region_outputs(
    shape: tuple[int, int],
    background: np.ndarray,
    region_outputs: dict[str, np.ndarray],
    regions: Iterable[dict[str, Any]],
) -> np.ndarray:
    output = background.copy()
    if output.shape != shape:
        raise ValueError(f"Background shape {output.shape} does not match {shape}")
    for region in regions:
        region_id = str(region["id"])
        if region_id not in region_outputs:
            raise KeyError(f"Missing cached output for region {region_id}")
        x0, y0, x1, y1 = region["bbox"]
        patch = region_outputs[region_id]
        expected = (y1 - y0, x1 - x0)
        if patch.shape != expected:
            raise ValueError(
                f"Region {region_id} patch shape {patch.shape} does not match {expected}"
            )
        output[y0:y1, x0:x1] = patch
    return np.clip(output, 0.0, 1.0)
