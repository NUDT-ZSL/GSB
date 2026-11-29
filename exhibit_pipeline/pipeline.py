"""End-to-end exhibit image processing and quality verification."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .color import (
    PolynomialCorrection,
    channel_monotonicity_check,
    fit_monotone_polynomial,
    patch_lab_statistics,
    polynomial_features,
)
from .compression import generate_candidates, sample_patch_rgb
from .errors import PipelineError
from .imageops import (
    clip01,
    detail_scale_from_mask,
    dilate_binary,
    from_uint8,
    gaussian_blur,
    gradient_magnitude,
    highpass_noise,
    local_maximum,
    local_minimum,
    luminance,
    masked_mean_gradient,
    masked_std,
    to_uint8,
)
from .io_utils import (
    cleanup_directory,
    commit_atomic_directory,
    prepare_atomic_directory,
    read_json,
    sha256_file,
    write_json,
)


SCHEMA_VERSION = "1.0"
SUPPORTED_THRESHOLD_METRICS = {
    "min_psnr_db",
    "min_ssim",
    "max_delta_e_mean",
    "min_edge_psnr_db",
    "max_edge_delta_e_mean",
}
ARTIFACT_THRESHOLD_METRICS = {
    "max_mean_delta_e",
    "min_flat_noise_reduction_pct",
    "min_detail_gradient_retention",
    "max_clipped_fraction",
}


@dataclass
class LoadedItem:
    item_id: str
    directory: str
    item_record: dict[str, Any]
    card: dict[str, Any]
    scan: np.ndarray
    scan_float: np.ndarray
    detail_mask: np.ndarray
    patch_ids: list[str]
    patch_roles: list[str]
    patch_bboxes: list[list[int]]
    measured_rgb: np.ndarray
    reference_rgb: np.ndarray
    input_hashes: dict[str, str]
    input_paths: dict[str, str]


def _missing(message: str, details: dict[str, Any] | None = None) -> PipelineError:
    return PipelineError("E_INPUT_MISSING", message, details)


def _config_invalid(message: str, details: dict[str, Any] | None = None) -> PipelineError:
    return PipelineError("E_CONFIG_INVALID", message, details)


def _require_mapping(
    mapping: dict[str, Any],
    key: str,
    *,
    context: str,
    code: str = "E_CONFIG_INVALID",
) -> dict[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise PipelineError(code, f"{context}.{key} is required and must be an object")
    return value


def _require_number(
    mapping: dict[str, Any],
    key: str,
    *,
    context: str,
    code: str = "E_CONFIG_INVALID",
    minimum: float | None = None,
) -> float:
    value = mapping.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise PipelineError(code, f"{context}.{key} is required and must be numeric")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise PipelineError(code, f"{context}.{key} must be finite")
    if minimum is not None and numeric < minimum:
        raise PipelineError(code, f"{context}.{key} must be >= {minimum}")
    return numeric


def _require_int(
    mapping: dict[str, Any],
    key: str,
    *,
    context: str,
    code: str = "E_CONFIG_INVALID",
    minimum: int | None = None,
) -> int:
    value = mapping.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise PipelineError(code, f"{context}.{key} is required and must be an integer")
    if minimum is not None and value < minimum:
        raise PipelineError(code, f"{context}.{key} must be >= {minimum}")
    return value


def validate_config(config: dict[str, Any]) -> None:
    for key in ("correction", "denoise", "sharpen", "candidates", "thresholds"):
        _require_mapping(config, key, context="config")
    correction = config["correction"]
    if _require_int(correction, "polynomial_degree", context="correction") != 2:
        raise _config_invalid("Only quadratic polynomial correction is supported")
    _require_number(correction, "ridge_lambda", context="correction", minimum=0.0)
    _require_int(correction, "nnls_iterations", context="correction", minimum=1)
    _require_number(correction, "nnls_tolerance", context="correction", minimum=0.0)
    if not isinstance(correction.get("include_cross_terms"), bool):
        raise _config_invalid("correction.include_cross_terms must be boolean")

    denoise = config["denoise"]
    for key in (
        "strong_sigma",
        "weak_sigma",
        "strong_weight",
        "detail_weak_blend",
        "flat_gradient_floor",
        "card_gradient_multiplier",
        "noise_highpass_sigma",
    ):
        _require_number(denoise, key, context="denoise", minimum=0.0)
    _require_int(denoise, "detail_guard_radius", context="denoise", minimum=0)
    if float(denoise["strong_weight"]) > 1.0 or float(denoise["detail_weak_blend"]) > 1.0:
        raise _config_invalid("denoise blend weights must not exceed 1")
    if float(denoise["weak_sigma"]) > float(denoise["strong_sigma"]):
        raise _config_invalid("denoise.weak_sigma must not exceed strong_sigma")

    sharpen = config["sharpen"]
    tiers = sharpen.get("tiers")
    if not isinstance(tiers, list) or not tiers:
        raise _config_invalid("sharpen.tiers must be a non-empty list")
    previous_limit = -math.inf
    for index, tier in enumerate(tiers):
        if not isinstance(tier, dict) or not isinstance(tier.get("name"), str):
            raise _config_invalid(f"sharpen.tiers[{index}] must contain a name")
        limit = _require_number(
            tier,
            "max_detail_scale_px",
            context=f"sharpen.tiers[{index}]",
            minimum=0.0,
        )
        if limit <= previous_limit:
            raise _config_invalid("sharpen tier scale limits must be strictly increasing")
        previous_limit = limit
        _require_number(tier, "radius", context=f"sharpen.tiers[{index}]", minimum=0.0)
        _require_number(tier, "gain", context=f"sharpen.tiers[{index}]", minimum=0.0)
    _require_int(sharpen, "mask_dilation_px", context="sharpen", minimum=0)
    _require_number(
        sharpen, "overshoot_window_multiplier", context="sharpen", minimum=0.0
    )

    candidates = config["candidates"]
    for key in ("jpeg_qualities", "webp_qualities"):
        values = candidates.get(key)
        if not isinstance(values, list) or not values:
            raise _config_invalid(f"candidates.{key} must be a non-empty list")
        for quality in values:
            if not isinstance(quality, int) or isinstance(quality, bool) or not 1 <= quality <= 100:
                raise _config_invalid(f"candidates.{key} values must be integers in [1, 100]")
        if len(set(values)) != len(values):
            raise _config_invalid(f"candidates.{key} must not contain duplicates")
    _require_int(candidates, "jpeg_subsampling", context="candidates", minimum=0)
    _require_int(candidates, "webp_method", context="candidates", minimum=0)
    if int(candidates["jpeg_subsampling"]) > 2:
        raise _config_invalid("candidates.jpeg_subsampling must be 0, 1, or 2")
    if not 0 <= int(candidates["webp_method"]) <= 6:
        raise _config_invalid("candidates.webp_method must be within [0, 6]")
    _require_int(candidates, "ssim_window", context="candidates", minimum=1)
    _require_number(
        candidates, "edge_gradient_percentile", context="candidates", minimum=0.0
    )
    if float(candidates["edge_gradient_percentile"]) > 100.0:
        raise _config_invalid("candidates.edge_gradient_percentile must be <= 100")

    thresholds = config["thresholds"]
    artifact = _require_mapping(thresholds, "artifact", context="thresholds")
    if set(artifact) != ARTIFACT_THRESHOLD_METRICS:
        raise _config_invalid(
            "thresholds.artifact must contain exactly the supported artifact metrics",
            {"supported": sorted(ARTIFACT_THRESHOLD_METRICS), "found": sorted(artifact)},
        )
    for metric in artifact:
        _require_number(artifact, metric, context="thresholds.artifact", minimum=0.0)
    candidate_thresholds = _require_mapping(
        thresholds, "candidates", context="thresholds"
    )
    for level in ("recommended", "usable"):
        level_values = _require_mapping(
            candidate_thresholds, level, context="thresholds.candidates"
        )
        if set(level_values) != SUPPORTED_THRESHOLD_METRICS:
            raise _config_invalid(
                f"thresholds.candidates.{level} must contain the supported candidate metrics",
                {
                    "supported": sorted(SUPPORTED_THRESHOLD_METRICS),
                    "found": sorted(level_values),
                },
            )
        for metric in level_values:
            _require_number(
                level_values,
                metric,
                context=f"thresholds.candidates.{level}",
                minimum=0.0,
            )
    for metric in ("min_psnr_db", "min_ssim", "max_delta_e_mean", "min_edge_psnr_db", "max_edge_delta_e_mean"):
        recommended_value = float(candidate_thresholds["recommended"][metric])
        usable_value = float(candidate_thresholds["usable"][metric])
        if metric.startswith("min_") and usable_value > recommended_value:
            raise _config_invalid(f"usable threshold {metric} must be no stricter than recommended")
        if metric.startswith("max_") and usable_value < recommended_value:
            raise _config_invalid(f"usable threshold {metric} must be no stricter than recommended")


def _resolve_input(root: Path, relative: Any) -> Path:
    if not isinstance(relative, str) or not relative:
        raise _missing("Input item file path is missing")
    path = (root / relative).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise PipelineError("E_CARD_INVALID", f"Input path escapes dataset root: {relative}") from exc
    return path


def _load_rgb(path: Path) -> tuple[np.ndarray, tuple[int, int]]:
    if not path.exists():
        raise _missing(f"Required input image is missing: {path}")
    try:
        with Image.open(path) as image:
            rgb = image.convert("RGB")
            array = np.asarray(rgb, dtype=np.uint8).copy()
            return array, (int(rgb.width), int(rgb.height))
    except Exception as exc:
        raise PipelineError(
            "E_IMAGE_DECODE", f"Input image cannot be decoded: {path}", {"reason": str(exc)}
        ) from exc


def _load_mask(path: Path, expected_size: tuple[int, int]) -> np.ndarray:
    if not path.exists():
        raise _missing(f"Required detail mask is missing: {path}")
    try:
        with Image.open(path) as image:
            mask_image = image.convert("L")
            size = (int(mask_image.width), int(mask_image.height))
            if size != expected_size:
                raise PipelineError(
                    "E_DIMENSION_MISMATCH",
                    "Detail mask dimensions do not match the scan image",
                    {"mask": size, "scan": expected_size, "path": str(path)},
                )
            return np.asarray(mask_image, dtype=np.uint8) > 127
    except PipelineError:
        raise
    except Exception as exc:
        raise PipelineError(
            "E_IMAGE_DECODE", f"Detail mask cannot be decoded: {path}", {"reason": str(exc)}
        ) from exc


def _extract_patch_fields(
    card: dict[str, Any],
    *,
    image_size: tuple[int, int],
    actual_count: int,
    expected_counts: list[tuple[str, Any]],
) -> tuple[list[str], list[str], list[list[int]], np.ndarray, np.ndarray]:
    declared_count = card.get("patch_count")
    if not isinstance(declared_count, int) or isinstance(declared_count, bool):
        raise _missing("color_card.patch_count is required and must be an integer")
    count_checks = [("color_card.patch_count", declared_count)]
    count_checks.extend(expected_counts)
    mismatched = [
        {"source": source, "expected": value, "actual": actual_count}
        for source, value in count_checks
        if value != actual_count
    ]
    if mismatched:
        raise PipelineError(
            "E_PATCH_COUNT",
            "Color-card patch count does not match the declared or configured count",
            {"mismatches": mismatched, "actual": actual_count},
        )
    raw_patches = card.get("patches")
    if not isinstance(raw_patches, list):
        raise _missing("color_card.patches is required and must be a list")
    if len(raw_patches) != actual_count:
        raise PipelineError(
            "E_PATCH_COUNT",
            "Color-card patch list length does not match patch_count",
            {"patch_count": actual_count, "list_length": len(raw_patches)},
        )
    width, height = image_size
    patch_ids: list[str] = []
    roles: list[str] = []
    bboxes: list[list[int]] = []
    measured: list[list[float]] = []
    reference: list[list[float]] = []
    for index, patch in enumerate(raw_patches):
        if not isinstance(patch, dict):
            raise PipelineError("E_CARD_INVALID", f"Patch {index} must be an object")
        patch_id = patch.get("id")
        role = patch.get("role")
        bbox = patch.get("bbox")
        measured_value = patch.get("measured_reflectance_rgb")
        reference_value = patch.get("reference_srgb")
        if not isinstance(patch_id, str) or not patch_id:
            raise _missing(f"color_card.patches[{index}].id is required")
        if role not in ("paper", "ink"):
            raise PipelineError(
                "E_CARD_INVALID", f"Patch {patch_id} role must be 'paper' or 'ink'"
            )
        if (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(isinstance(value, int) and not isinstance(value, bool) for value in bbox)
        ):
            raise _missing(f"color_card.patches[{index}].bbox must contain four integers")
        x, y, patch_width, patch_height = bbox
        if patch_width <= 0 or patch_height <= 0 or x < 0 or y < 0:
            raise PipelineError("E_CARD_INVALID", f"Patch {patch_id} has an invalid bbox")
        if x + patch_width > width or y + patch_height > height:
            raise PipelineError(
                "E_DIMENSION_MISMATCH",
                f"Patch {patch_id} lies outside the scan image",
                {"bbox": bbox, "image_size": [width, height]},
            )
        for field_name, value in (
            ("measured_reflectance_rgb", measured_value),
            ("reference_srgb", reference_value),
        ):
            if (
                not isinstance(value, list)
                or len(value) != 3
                or not all(
                    isinstance(channel, (int, float)) and not isinstance(channel, bool)
                    for channel in value
                )
            ):
                raise _missing(
                    f"color_card.patches[{index}].{field_name} must contain three numbers"
                )
            if not all(0.0 <= float(channel) <= 1.0 for channel in value):
                raise PipelineError(
                    "E_CARD_INVALID",
                    f"Patch {patch_id} {field_name} values must be within [0, 1]",
                )
        patch_ids.append(patch_id)
        roles.append(role)
        bboxes.append([int(value) for value in bbox])
        measured.append([float(value) for value in measured_value])
        reference.append([float(value) for value in reference_value])
    if len(set(patch_ids)) != len(patch_ids):
        raise PipelineError("E_CARD_INVALID", "Color-card patch ids must be unique")
    return (
        patch_ids,
        roles,
        bboxes,
        np.asarray(measured, dtype=np.float64),
        np.asarray(reference, dtype=np.float64),
    )


def load_item(
    input_root: Path,
    manifest: dict[str, Any],
    item_record: dict[str, Any],
    config: dict[str, Any],
) -> LoadedItem:
    item_id = item_record.get("id")
    directory = item_record.get("directory")
    files = item_record.get("files")
    if not isinstance(item_id, str) or not item_id:
        raise _missing("Manifest item id is missing")
    if item_id in (".", "..") or "/" in item_id or "\\" in item_id:
        raise PipelineError(
            "E_CARD_INVALID",
            f"Manifest item id is not a safe path component: {item_id!r}",
        )
    if not isinstance(directory, str) or not directory:
        raise _missing(f"Manifest item {item_id} directory is missing")
    if not isinstance(files, dict):
        raise _missing(f"Manifest item {item_id} files are missing")

    scan_path = _resolve_input(input_root, files.get("scan"))
    card_path = _resolve_input(input_root, files.get("color_card"))
    mask_path = _resolve_input(input_root, files.get("detail_mask"))
    scan, image_size = _load_rgb(scan_path)
    detail_mask = _load_mask(mask_path, image_size)
    card = read_json(card_path)
    card_item_id = card.get("item_id")
    if card_item_id is not None and card_item_id != item_id:
        raise PipelineError(
            "E_CARD_INVALID",
            "Color-card item_id does not match the manifest",
            {"manifest_item_id": item_id, "card_item_id": card_item_id},
        )
    image_metadata = card.get("image")
    if not isinstance(image_metadata, dict):
        raise _missing("color_card.image dimensions are required")
    declared_width = image_metadata.get("width")
    declared_height = image_metadata.get("height")
    if not isinstance(declared_width, int) or not isinstance(declared_height, int):
        raise _missing("color_card.image.width and height must be integers")
    if (declared_width, declared_height) != image_size:
        raise PipelineError(
            "E_DIMENSION_MISMATCH",
            "Scan image dimensions do not match color-card metadata",
            {
                "scan_size": [image_size[0], image_size[1]],
                "card_size": [declared_width, declared_height],
            },
        )
    if "width" in item_record and "height" in item_record:
        if (item_record["width"], item_record["height"]) != image_size:
            raise PipelineError(
                "E_DIMENSION_MISMATCH",
                "Scan image dimensions do not match manifest metadata",
                {
                    "scan_size": [image_size[0], image_size[1]],
                    "manifest_size": [item_record["width"], item_record["height"]],
                },
            )
    raw_patches = card.get("patches")
    if not isinstance(raw_patches, list):
        raise _missing("color_card.patches is required and must be a list")
    actual_count = len(raw_patches)
    expected_counts: list[tuple[str, Any]] = []
    if "expected_patch_count" in config:
        expected_counts.append(("config.expected_patch_count", config["expected_patch_count"]))
    if "expected_patch_count" in manifest:
        expected_counts.append(
            ("manifest.expected_patch_count", manifest["expected_patch_count"])
        )
    if "expected_patch_count" in card:
        expected_counts.append(
            ("color_card.expected_patch_count", card["expected_patch_count"])
        )
    for source, value in expected_counts:
        if not isinstance(value, int) or isinstance(value, bool):
            raise _missing(f"{source} must be an integer")
    patch_ids, roles, bboxes, measured, reference = _extract_patch_fields(
        card,
        image_size=image_size,
        actual_count=actual_count,
        expected_counts=expected_counts,
    )
    input_paths = {
        "scan": scan_path.relative_to(input_root.resolve()).as_posix(),
        "color_card": card_path.relative_to(input_root.resolve()).as_posix(),
        "detail_mask": mask_path.relative_to(input_root.resolve()).as_posix(),
    }
    input_hashes = {
        "scan": sha256_file(scan_path),
        "color_card": sha256_file(card_path),
        "detail_mask": sha256_file(mask_path),
    }
    return LoadedItem(
        item_id=item_id,
        directory=directory,
        item_record=item_record,
        card=card,
        scan=scan,
        scan_float=from_uint8(scan),
        detail_mask=detail_mask,
        patch_ids=patch_ids,
        patch_roles=roles,
        patch_bboxes=bboxes,
        measured_rgb=measured,
        reference_rgb=reference,
        input_hashes=input_hashes,
        input_paths=input_paths,
    )


def _patch_region_mask(shape: tuple[int, int], bboxes: list[list[int]]) -> np.ndarray:
    mask = np.zeros(shape, dtype=bool)
    for x, y, width, height in bboxes:
        mask[y : y + height, x : x + width] = True
    return mask


def _patch_core_mask(
    shape: tuple[int, int],
    bboxes: list[list[int]],
    *,
    margin_fraction: float = 0.22,
) -> np.ndarray:
    mask = np.zeros(shape, dtype=bool)
    for x, y, width, height in bboxes:
        margin_x = max(1, int(round(width * margin_fraction)))
        margin_y = max(1, int(round(height * margin_fraction)))
        x0 = x + margin_x
        x1 = x + width - margin_x
        y0 = y + margin_y
        y1 = y + height - margin_y
        mask[y0:y1, x0:x1] = True
    return mask


def _flat_region_measurement(
    image: np.ndarray,
    detail_mask: np.ndarray,
    card_core_mask: np.ndarray,
    card_exclusion_mask: np.ndarray,
    denoise_config: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    smooth_gray = luminance(gaussian_blur(image, 0.65))
    gradient = gradient_magnitude(smooth_gray)
    card_values = gradient[card_core_mask]
    card_p95 = float(np.percentile(card_values, 95.0)) if card_values.size else 0.0
    threshold = max(
        float(denoise_config["flat_gradient_floor"]),
        float(denoise_config["card_gradient_multiplier"]) * card_p95,
    )
    guard = dilate_binary(detail_mask, int(denoise_config["detail_guard_radius"]))
    flat = (~guard) & (~card_exclusion_mask) & (gradient <= threshold)
    flat[:4, :] = False
    flat[-4:, :] = False
    flat[:, :4] = False
    flat[:, -4:] = False
    minimum_pixels = max(64, int(flat.size * 0.005))
    if int(flat.sum()) < minimum_pixels:
        eligible = (~guard) & (~card_exclusion_mask)
        eligible[:4, :] = False
        eligible[-4:, :] = False
        eligible[:, :4] = False
        eligible[:, -4:] = False
        values = gradient[eligible]
        if values.size:
            fallback_threshold = float(np.percentile(values, 35.0))
            flat = eligible & (gradient <= fallback_threshold)
            threshold = max(threshold, fallback_threshold)
    return flat, {
        "flat_gradient_threshold": float(threshold),
        "card_gradient_p95": card_p95,
        "flat_pixel_count": int(flat.sum()),
        "flat_pixel_fraction": float(flat.mean()),
        "guard_radius_px": int(denoise_config["detail_guard_radius"]),
    }


def _noise_measurements(
    before: np.ndarray,
    after: np.ndarray,
    flat_mask: np.ndarray,
    sigma: float,
) -> dict[str, Any]:
    before_luma = highpass_noise(luminance(before), sigma)
    after_luma = highpass_noise(luminance(after), sigma)
    before_std = masked_std(before_luma, flat_mask)
    after_std = masked_std(after_luma, flat_mask)
    per_channel_before = []
    per_channel_after = []
    for channel in range(3):
        per_channel_before.append(
            masked_std(highpass_noise(before[..., channel], sigma), flat_mask)
        )
        per_channel_after.append(
            masked_std(highpass_noise(after[..., channel], sigma), flat_mask)
        )
    if before_std > 0.0:
        reduction_pct = (1.0 - after_std / before_std) * 100.0
    else:
        reduction_pct = 0.0 if after_std == 0.0 else -100.0
    return {
        "metric": f"standard deviation of sigma-{sigma:g} high-pass luminance residual",
        "highpass_sigma": float(sigma),
        "std_before": before_std,
        "std_after": after_std,
        "absolute_reduction": before_std - after_std,
        "reduction_pct": float(reduction_pct),
        "std_before_rgb": per_channel_before,
        "std_after_rgb": per_channel_after,
    }


def _denoise(
    image: np.ndarray,
    detail_mask: np.ndarray,
    card_core_mask: np.ndarray,
    card_exclusion_mask: np.ndarray,
    config: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any], np.ndarray, dict[str, Any]]:
    denoise_config = config["denoise"]
    smooth_gray = luminance(gaussian_blur(image, 0.65))
    gradient = gradient_magnitude(smooth_gray)
    card_values = gradient[card_core_mask]
    card_p95 = float(np.percentile(card_values, 95.0)) if card_values.size else 0.0
    gradient_scale = max(
        float(denoise_config["flat_gradient_floor"]),
        float(denoise_config["card_gradient_multiplier"]) * card_p95,
    )
    flat_confidence = np.exp(-((gradient / max(gradient_scale, 1e-12)) ** 2))
    weak = gaussian_blur(image, float(denoise_config["weak_sigma"]))
    strong = gaussian_blur(image, float(denoise_config["strong_sigma"]))
    extra_weight = float(denoise_config["strong_weight"]) * flat_confidence
    extra_weight[card_core_mask] = float(denoise_config["strong_weight"])
    detail_guard = dilate_binary(detail_mask, 1)
    extra_weight[detail_guard] = 0.0
    output = weak + extra_weight[..., None] * (strong - weak)
    detail_blend = float(denoise_config["detail_weak_blend"])
    output[detail_guard] = (
        (1.0 - detail_blend) * image[detail_guard] + detail_blend * weak[detail_guard]
    )
    output = clip01(output)
    flat_mask, flat_measurement = _flat_region_measurement(
        image,
        detail_mask,
        card_core_mask,
        card_exclusion_mask,
        denoise_config,
    )
    noise = _noise_measurements(
        image,
        output,
        flat_mask,
        float(denoise_config["noise_highpass_sigma"]),
    )
    gradient_before = masked_mean_gradient(luminance(image), detail_mask)
    gradient_after = masked_mean_gradient(luminance(output), detail_mask)
    retention = gradient_after / gradient_before if gradient_before > 0.0 else 1.0
    stats = {
        "flat_region": flat_measurement,
        "noise": noise,
        "detail_gradient_before": gradient_before,
        "detail_gradient_after": gradient_after,
        "detail_gradient_retention": float(retention),
        "gradient_scale": float(gradient_scale),
        "card_gradient_p95": card_p95,
        "parameters": {
            "strong_sigma": float(denoise_config["strong_sigma"]),
            "weak_sigma": float(denoise_config["weak_sigma"]),
            "strong_weight": float(denoise_config["strong_weight"]),
            "detail_weak_blend": float(denoise_config["detail_weak_blend"]),
        },
    }
    return output, stats, flat_mask, flat_measurement


def _select_sharpen_tier(scale_px: float, sharpen_config: dict[str, Any]) -> dict[str, Any]:
    for tier in sharpen_config["tiers"]:
        if scale_px <= float(tier["max_detail_scale_px"]):
            return tier
    return sharpen_config["tiers"][-1]


def _sharpen(
    image: np.ndarray,
    detail_mask: np.ndarray,
    config: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    sharpen_config = config["sharpen"]
    scale_px = detail_scale_from_mask(detail_mask)
    tier = _select_sharpen_tier(scale_px, sharpen_config)
    radius = float(tier["radius"])
    gain = float(tier["gain"])
    support_radius = max(
        int(sharpen_config["mask_dilation_px"]),
        int(math.ceil(radius * 1.5)),
    )
    support = dilate_binary(detail_mask, support_radius)
    mask_float = support.astype(np.float64)
    soft_weight = gaussian_blur(mask_float, max(0.35, radius * 0.6))
    weight = np.clip(soft_weight, 0.0, 1.0) * support.astype(np.float64)
    blurred = gaussian_blur(image, radius)
    detail_layer = image - blurred
    proposed = image + gain * weight[..., None] * detail_layer
    window = int(
        math.ceil(radius * float(sharpen_config["overshoot_window_multiplier"])) * 2 + 1
    )
    lower = local_minimum(image, window)
    upper = local_maximum(image, window)
    clamped = np.clip(proposed, lower, upper)
    limited = np.clip(clamped, 0.0, 1.0)
    changed = support & np.any(np.abs(limited - image) > 1e-12, axis=-1)
    clamped_pixels = changed & (
        np.any((proposed < lower - 1e-12) | (proposed > upper + 1e-12), axis=-1)
    )
    enhancement = np.abs(limited - image)
    enhancement_mean = (
        float(enhancement[detail_mask].mean()) if np.any(detail_mask) else 0.0
    )
    enhancement_max = (
        float(enhancement[detail_mask].max()) if np.any(detail_mask) else 0.0
    )
    gradient_before = masked_mean_gradient(luminance(image), detail_mask)
    gradient_after = masked_mean_gradient(luminance(limited), detail_mask)
    ratio = gradient_after / gradient_before if gradient_before > 0.0 else 1.0
    new_extrema = np.count_nonzero(
        np.any((limited < lower - 1e-12) | (limited > upper + 1e-12), axis=-1)
    )
    stats = {
        "detail_scale_px": float(scale_px),
        "selected_tier": str(tier["name"]),
        "radius": radius,
        "gain": gain,
        "mask_dilation_px": int(sharpen_config["mask_dilation_px"]),
        "overshoot_window_px": window,
        "enhancement_mean_abs": enhancement_mean,
        "enhancement_max_abs": enhancement_max,
        "detail_gradient_before": gradient_before,
        "detail_gradient_after": gradient_after,
        "detail_gradient_ratio": float(ratio),
        "clamped_pixel_count": int(np.count_nonzero(clamped_pixels)),
        "clamped_pixel_fraction_of_support": float(
            np.count_nonzero(clamped_pixels) / max(1, np.count_nonzero(support))
        ),
        "new_local_extrema_pixels": int(new_extrema),
        "overshoot_limited": bool(new_extrema == 0),
    }
    return limited, stats


def _artifact_quality(
    color_stats: dict[str, Any],
    denoise_stats: dict[str, Any],
    clipped_fraction: float,
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    checks = [
        {
            "metric": "mean_delta_e",
            "actual": float(color_stats["overall"]["mean"]),
            "operator": "<=",
            "threshold": float(thresholds["max_mean_delta_e"]),
            "passed": float(color_stats["overall"]["mean"])
            <= float(thresholds["max_mean_delta_e"]),
        },
        {
            "metric": "flat_noise_reduction_pct",
            "actual": float(denoise_stats["noise"]["reduction_pct"]),
            "operator": ">=",
            "threshold": float(thresholds["min_flat_noise_reduction_pct"]),
            "passed": float(denoise_stats["noise"]["reduction_pct"])
            >= float(thresholds["min_flat_noise_reduction_pct"]),
        },
        {
            "metric": "detail_gradient_retention",
            "actual": float(denoise_stats["detail_gradient_retention"]),
            "operator": ">=",
            "threshold": float(thresholds["min_detail_gradient_retention"]),
            "passed": float(denoise_stats["detail_gradient_retention"])
            >= float(thresholds["min_detail_gradient_retention"]),
        },
        {
            "metric": "clipped_fraction",
            "actual": float(clipped_fraction),
            "operator": "<=",
            "threshold": float(thresholds["max_clipped_fraction"]),
            "passed": float(clipped_fraction) <= float(thresholds["max_clipped_fraction"]),
        },
    ]
    triggered = [check for check in checks if not check["passed"]]
    color_qualified = checks[0]["passed"]
    qualified = color_qualified and all(check["passed"] for check in checks[1:])
    reasons = []
    if not color_qualified:
        reasons.append(
            "平均 ΔE00 超过展陈阈值，该件文物判为不合格。"
            f"最大误差色块为 {color_stats['max_error_patch']['patch_id']}。"
        )
    for check in triggered[1:]:
        reasons.append(
            f"{check['metric']} 为 {check['actual']:.8g}，未满足 {check['operator']} "
            f"{check['threshold']:.8g}。"
        )
    if not reasons:
        reasons.append("色彩、噪声抑制、细节保持与溢出指标均满足展陈阈值。")
    return {
        "status": "合格" if qualified else "不合格",
        "qualified": bool(qualified),
        "color_qualified": bool(color_qualified),
        "checks": checks,
        "triggered_thresholds": triggered,
        "reasons": reasons,
    }


def _write_coefficients(
    path: Path,
    item_id: str,
    correction: PolynomialCorrection,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["item_id", "output_channel", "feature", "coefficient"])
        for channel, channel_name in enumerate(("R", "G", "B")):
            for index, feature in enumerate(correction.feature_names):
                writer.writerow(
                    [
                        item_id,
                        channel_name,
                        feature,
                        format(float(correction.coefficients[channel, index]), ".12g"),
                    ]
                )


def _save_image(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(to_uint8(image), mode="RGB").save(
        path, format="PNG", compress_level=6, optimize=False
    )


def process_item(
    item: LoadedItem,
    config: dict[str, Any],
    staging_root: Path,
    relative_item_dir: str,
) -> dict[str, Any]:
    output_item_dir = staging_root / relative_item_dir
    output_item_dir.mkdir(parents=True, exist_ok=True)
    correction_config = config["correction"]
    observed_patches = sample_patch_rgb(item.scan_float, item.patch_bboxes)
    correction = fit_monotone_polynomial(
        observed_patches,
        item.reference_rgb,
        ridge_lambda=float(correction_config["ridge_lambda"]),
        iterations=int(correction_config["nnls_iterations"]),
        tolerance=float(correction_config["nnls_tolerance"]),
        include_cross_terms=bool(correction_config["include_cross_terms"]),
    )
    features = polynomial_features(item.scan_float, correction.include_cross_terms)
    raw_corrected = features @ correction.coefficients.T
    raw_corrected = raw_corrected.reshape(item.scan_float.shape)
    clipped_mask = (raw_corrected < 0.0) | (raw_corrected > 1.0)
    clipped_fraction = float(np.count_nonzero(clipped_mask) / clipped_mask.size)
    clipped_fraction_rgb = [
        float(np.count_nonzero(clipped_mask[..., channel]) / clipped_mask[..., channel].size)
        for channel in range(3)
    ]
    corrected = clip01(raw_corrected)
    monotonicity = channel_monotonicity_check(correction)
    predicted_patch = correction.apply(observed_patches)
    fit_residual = predicted_patch - item.reference_rgb
    fit_rmse = float(np.sqrt(np.mean(fit_residual * fit_residual)))
    corrected_patch = sample_patch_rgb(corrected, item.patch_bboxes)
    color_stats = patch_lab_statistics(
        item.patch_ids,
        item.patch_roles,
        corrected_patch,
        item.reference_rgb,
    )
    observations = []
    for index, patch_id in enumerate(item.patch_ids):
        observations.append(
            {
                "patch_id": patch_id,
                "observed_scan_rgb": [float(value) for value in observed_patches[index]],
                "measured_reflectance_rgb": [
                    float(value) for value in item.measured_rgb[index]
                ],
                "reference_srgb": [float(value) for value in item.reference_rgb[index]],
                "polynomial_prediction_rgb": [
                    float(value) for value in predicted_patch[index]
                ],
                "mapping_residual_rgb": [float(value) for value in fit_residual[index]],
            }
        )
    correction_report = {
        "feature_names": list(correction.feature_names),
        "coefficient_matrix": [
            [float(value) for value in row] for row in correction.coefficients
        ],
        "coefficient_matrix_shape": [
            int(correction.coefficients.shape[0]),
            int(correction.coefficients.shape[1]),
        ],
        "intercept_included": True,
        "constraint": "nonnegative coefficients on monotone quadratic basis",
        "ridge_lambda": correction.ridge_lambda,
        "fit_rmse_rgb": fit_rmse,
        "observations": observations,
        "monotonicity": monotonicity,
        "clipped_fraction": clipped_fraction,
        "clipped_fraction_rgb": clipped_fraction_rgb,
        "pixel_sampling": "channel median in the central 56% of each patch bbox",
    }

    card_mask = _patch_region_mask(item.scan.shape[:2], item.patch_bboxes)
    card_core_mask = _patch_core_mask(item.scan.shape[:2], item.patch_bboxes)
    denoised, denoise_stats, _, _ = _denoise(
        corrected,
        item.detail_mask,
        card_core_mask,
        card_mask,
        config,
    )
    enhanced, sharpen_stats = _sharpen(denoised, item.detail_mask, config)
    enhanced_u8 = to_uint8(enhanced)
    enhanced_baseline = from_uint8(enhanced_u8)

    enhanced_gradient = gradient_magnitude(luminance(enhanced_baseline))
    detail_gradient = enhanced_gradient[item.detail_mask]
    if detail_gradient.size:
        edge_threshold = max(
            float(denoise_stats["flat_region"]["flat_gradient_threshold"]),
            float(
                np.percentile(
                    detail_gradient,
                    float(config["candidates"]["edge_gradient_percentile"]),
                )
            ),
        )
        edge_mask = item.detail_mask & (enhanced_gradient >= edge_threshold)
        if np.count_nonzero(edge_mask) < 8:
            edge_mask = item.detail_mask.copy()
    else:
        edge_threshold = 0.0
        edge_mask = np.zeros_like(item.detail_mask, dtype=bool)

    _save_image(output_item_dir / "01_corrected.png", corrected)
    _save_image(output_item_dir / "02_denoised.png", denoised)
    _save_image(output_item_dir / "03_enhanced.png", enhanced_baseline)
    Image.fromarray(np.where(edge_mask, 255, 0).astype(np.uint8), mode="L").save(
        output_item_dir / "edge_mask.png",
        format="PNG",
        compress_level=6,
        optimize=False,
    )
    _write_coefficients(output_item_dir / "correction_coefficients.csv", item.item_id, correction)

    artifact_quality = _artifact_quality(
        color_stats,
        denoise_stats,
        clipped_fraction,
        config["thresholds"]["artifact"],
    )
    candidates = generate_candidates(
        item_id=item.item_id,
        baseline_rgb=enhanced_baseline,
        output_item_dir=output_item_dir,
        candidate_config=config["candidates"],
        threshold_config=config["thresholds"]["candidates"],
        patch_bboxes=item.patch_bboxes,
        reference_rgb=item.reference_rgb,
        patch_ids=item.patch_ids,
        patch_roles=item.patch_roles,
        edge_mask=edge_mask,
        relative_item_dir=relative_item_dir,
    )
    grade_counts = {"推荐": 0, "可用": 0, "拒绝": 0}
    for candidate in candidates:
        grade_counts[candidate["grade"]] += 1
    candidate_summary = {
        "count": len(candidates),
        "grade_counts": grade_counts,
        "library_eligible_candidate_ids": [
            candidate["candidate_id"]
            for candidate in candidates
            if candidate["library_eligible"]
        ],
        "recommended_candidate_ids": [
            candidate["candidate_id"]
            for candidate in candidates
            if candidate["grade"] == "推荐"
        ],
        "usable_candidate_ids": [
            candidate["candidate_id"]
            for candidate in candidates
            if candidate["grade"] == "可用"
        ],
        "rejected_candidate_ids": [
            candidate["candidate_id"]
            for candidate in candidates
            if candidate["grade"] == "拒绝"
        ],
    }
    report = {
        "item_id": item.item_id,
        "status": artifact_quality["status"],
        "qualified": artifact_quality["qualified"],
        "verification": {
            "mean_delta_e": color_stats["overall"]["mean"],
            "paper_mean_delta_e": color_stats["paper"]["mean"],
            "ink_mean_delta_e": color_stats["ink"]["mean"],
            "max_delta_e_patch_id": color_stats["max_error_patch"]["patch_id"],
            "noise_std_before": denoise_stats["noise"]["std_before"],
            "noise_std_after": denoise_stats["noise"]["std_after"],
            "noise_reduction_pct": denoise_stats["noise"]["reduction_pct"],
            "detail_gradient_retention": denoise_stats["detail_gradient_retention"],
            "sharpen_detail_gradient_ratio": sharpen_stats["detail_gradient_ratio"],
            "correction_monotonic": monotonicity["monotonic"],
        },
        "input": {
            "paths": item.input_paths,
            "sha256": item.input_hashes,
            "image_size": [int(item.scan.shape[1]), int(item.scan.shape[0])],
            "patch_count": len(item.patch_ids),
        },
        "correction": correction_report,
        "color_error": color_stats,
        "artifact_quality": artifact_quality,
        "denoise": denoise_stats,
        "sharpen": sharpen_stats,
        "edge_region": {
            "definition": "annotated detail pixels at or above the configured local-gradient percentile",
            "gradient_percentile": float(config["candidates"]["edge_gradient_percentile"]),
            "gradient_threshold": float(edge_threshold),
            "pixel_count": int(np.count_nonzero(edge_mask)),
        },
        "candidates": candidates,
        "candidate_summary": candidate_summary,
        "outputs": {
            "corrected": f"{relative_item_dir}/01_corrected.png",
            "denoised": f"{relative_item_dir}/02_denoised.png",
            "enhanced": f"{relative_item_dir}/03_enhanced.png",
            "edge_mask": f"{relative_item_dir}/edge_mask.png",
            "correction_coefficients": f"{relative_item_dir}/correction_coefficients.csv",
            "item_report": f"{relative_item_dir}/item_report.json",
        },
    }
    write_json(output_item_dir / "item_report.json", report)
    return report


def _write_candidate_table(path: Path, item_reports: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "item_id",
        "candidate_id",
        "format",
        "quality",
        "parameters_json",
        "file",
        "file_size_bytes",
        "lossless_reference",
        "psnr_db",
        "ssim",
        "delta_e_mean",
        "delta_e_paper",
        "delta_e_ink",
        "delta_e_max",
        "edge_psnr_db",
        "edge_ssim",
        "edge_rmse",
        "edge_mae",
        "edge_delta_e_mean",
        "grade",
        "library_disposition",
        "triggered_thresholds",
        "grade_reasons",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for item_report in item_reports:
            for candidate in item_report["candidates"]:
                metrics = candidate["metrics"]
                edge = metrics["edge"]
                triggered = ";".join(
                    f"{check['level']}:{check['metric']}:{check['operator']}:{check['threshold']}"
                    for check in candidate["triggered_thresholds"]
                )
                writer.writerow(
                    {
                        "item_id": item_report["item_id"],
                        "candidate_id": candidate["candidate_id"],
                        "format": candidate["format"],
                        "quality": "" if candidate["quality"] is None else candidate["quality"],
                        "parameters_json": json.dumps(
                            candidate["parameters"],
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        "file": candidate["file"],
                        "file_size_bytes": candidate["file_size_bytes"],
                        "lossless_reference": str(candidate["lossless_reference"]).lower(),
                        "psnr_db": "inf"
                        if metrics["psnr_db"] is None
                        else format(float(metrics["psnr_db"]), ".8f"),
                        "ssim": format(float(metrics["ssim"]), ".10f"),
                        "delta_e_mean": format(float(metrics["delta_e_mean"]), ".8f"),
                        "delta_e_paper": format(float(metrics["delta_e_paper"]), ".8f"),
                        "delta_e_ink": format(float(metrics["delta_e_ink"]), ".8f"),
                        "delta_e_max": format(float(metrics["delta_e_max"]), ".8f"),
                        "edge_psnr_db": "inf"
                        if edge["psnr_db"] is None
                        else format(float(edge["psnr_db"]), ".8f"),
                        "edge_ssim": format(float(edge["ssim"]), ".10f"),
                        "edge_rmse": format(float(edge["rmse"]), ".10f"),
                        "edge_mae": format(float(edge["mae"]), ".10f"),
                        "edge_delta_e_mean": format(
                            float(edge["delta_e_mean"]), ".8f"
                        ),
                        "grade": candidate["grade"],
                        "library_disposition": candidate["library_disposition"],
                        "triggered_thresholds": triggered,
                        "grade_reasons": " | ".join(candidate["grade_reasons"]),
                    }
                )


def process_dataset(
    input_dir: Path | str,
    config_path: Path | str,
    output_dir: Path | str,
    *,
    item_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    input_root = Path(input_dir).resolve()
    config_file = Path(config_path).resolve()
    output_root = Path(output_dir).resolve()
    if output_root == input_root:
        raise _config_invalid("Output directory must not replace the input dataset")
    manifest_path = input_root / "manifest.json"
    manifest = read_json(manifest_path)
    config = read_json(config_file)
    validate_config(config)
    raw_items = manifest.get("items")
    if not isinstance(raw_items, list):
        raise _missing("manifest.items is required and must be a list")
    if item_id is not None:
        selected_records = [
            record for record in raw_items if isinstance(record, dict) and record.get("id") == item_id
        ]
        if not selected_records:
            raise PipelineError(
                "E_ITEM_NOT_FOUND",
                f"Requested item does not exist: {item_id}",
                {"available": [record.get("id") for record in raw_items if isinstance(record, dict)]},
            )
        if len(selected_records) != 1:
            raise PipelineError(
                "E_CARD_INVALID", f"Manifest contains duplicate item id: {item_id}"
            )
    else:
        selected_records = [record for record in raw_items if isinstance(record, dict)]
        if len(selected_records) != len(raw_items):
            raise _missing("Every manifest item must be an object")
        if not selected_records:
            raise _missing("Manifest contains no items")

    loaded_items = [
        load_item(input_root, manifest, record, config) for record in selected_records
    ]
    staging = prepare_atomic_directory(output_root, force)
    item_reports: list[dict[str, Any]] = []
    try:
        for item in loaded_items:
            relative_item_dir = f"items/{item.item_id}"
            item_reports.append(
                process_item(item, config, staging, relative_item_dir)
            )
        grade_counts = {"推荐": 0, "可用": 0, "拒绝": 0}
        for item_report in item_reports:
            for grade, count in item_report["candidate_summary"]["grade_counts"].items():
                grade_counts[grade] += int(count)
        report = {
            "schema_version": SCHEMA_VERSION,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "mode": "single" if item_id is not None else "batch",
            "selected_item_id": item_id,
            "input": {
                "root": str(input_root),
                "manifest_sha256": sha256_file(manifest_path),
            },
            "config": {
                "path": str(config_file),
                "sha256": sha256_file(config_file),
                "effective": config,
            },
            "items": item_reports,
            "summary": {
                "item_count": len(item_reports),
                "qualified_item_count": sum(
                    1 for item_report in item_reports if item_report["qualified"]
                ),
                "unqualified_item_ids": [
                    item_report["item_id"]
                    for item_report in item_reports
                    if not item_report["qualified"]
                ],
                "candidate_grade_counts": grade_counts,
                "library_eligible_candidates": {
                    item_report["item_id"]: item_report["candidate_summary"][
                        "library_eligible_candidate_ids"
                    ]
                    for item_report in item_reports
                },
                "report_is_deterministic_except_generated_at_utc": True,
            },
        }
        write_json(staging / "report.json", report)
        _write_candidate_table(staging / "candidates.csv", item_reports)
        commit_atomic_directory(staging, output_root)
        return report
    except PipelineError:
        cleanup_directory(staging)
        raise
    except Exception as exc:
        cleanup_directory(staging)
        raise PipelineError(
            "E_PROCESSING",
            "Image processing failed before a complete result was produced",
            {"reason": f"{type(exc).__name__}: {exc}"},
        ) from exc

