from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from scipy import ndimage

from .utils import (
    load_gray,
    load_json,
    load_rgb,
    load_rgba,
    save_gray,
    save_rgb,
    save_rgba,
    write_json,
)


BUSINESS_ERRORS = {
    "E_BBOX_OUT_OF_BOUNDS": "粗定位矩形越界",
    "E_MISSING_COLOR_HINT": "缺少有效的颜色提示",
    "E_DUPLICATE_STEP": "装配步骤号重复",
    "E_UNKNOWN_PART": "步骤表引用了不存在的零件",
    "E_MISSING_STEP": "零件没有装配步骤",
    "E_MISSING_TRUTH": "缺少解析轮廓真值",
    "E_INVALID_MANIFEST": "清单格式错误",
}


@dataclass
class PartInput:
    part_id: str
    view_id: str
    bbox: list[int]
    color: np.ndarray
    material: str
    opacity: float
    step: int
    order_index: int
    bbox_was_clipped: bool
    truth_mask_path: Path
    truth_contour_path: Path
    truth_alpha_path: Path


def _error(
    code: str,
    message: str,
    *,
    part_id: str | None = None,
    view_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "severity": "error",
        "part_id": part_id,
        "view_id": view_id,
        "details": details or {},
    }


def manifest_parts(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {part["id"]: part for part in manifest.get("parts", []) if "id" in part}


def step_order(manifest: dict[str, Any]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Return a stable effective order and business errors for the step table."""

    parts = manifest_parts(manifest)
    entries = manifest.get("steps", [])
    errors: list[dict[str, Any]] = []
    order: dict[str, int] = {}
    seen_steps: dict[int, str] = {}
    duplicates_reported: set[int] = set()

    for index, entry in enumerate(entries):
        part_id = entry.get("part_id")
        step = entry.get("step")
        if part_id not in parts:
            errors.append(
                _error(
                    "E_UNKNOWN_PART",
                    f"步骤表引用未知零件 {part_id!r}",
                    part_id=str(part_id),
                    details={"step": step},
                )
            )
            continue
        if not isinstance(step, int) or step < 1:
            errors.append(
                _error(
                    "E_INVALID_MANIFEST",
                    f"零件 {part_id} 的步骤号必须是正整数",
                    part_id=part_id,
                    details={"step": step},
                )
            )
            continue
        if step in seen_steps:
            if step not in duplicates_reported:
                errors.append(
                    _error(
                        "E_DUPLICATE_STEP",
                        f"装配步骤号 {step} 重复：{seen_steps[step]} 与 {part_id}",
                        part_id=part_id,
                        details={"step": step, "part_ids": [seen_steps[step], part_id]},
                    )
                )
                duplicates_reported.add(step)
        else:
            seen_steps[step] = part_id
        order[part_id] = index

    for part_id, part in parts.items():
        if part_id not in order:
            inserted = len(order)
            order[part_id] = inserted
            errors.append(
                _error(
                    "E_MISSING_STEP",
                    f"零件 {part_id} 没有装配步骤，追加到末尾",
                    part_id=part_id,
                    details={"effective_order": inserted},
                )
            )
    return order, errors


def _valid_color(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 3
        and all(isinstance(component, (int, float)) and 0 <= float(component) <= 255 for component in value)
    )


def build_part_inputs(
    manifest: dict[str, Any],
    dataset_dir: Path,
    view: dict[str, Any],
) -> tuple[list[PartInput], list[dict[str, Any]]]:
    parts = manifest_parts(manifest)
    order, errors = step_order(manifest)
    width = int(manifest.get("canvas", {}).get("width", 0))
    height = int(manifest.get("canvas", {}).get("height", 0))
    view_id = str(view.get("id", "unknown"))
    placements = view.get("parts", {})
    result: list[PartInput] = []

    for part_id, part in parts.items():
        placement = placements.get(part_id)
        if not isinstance(placement, dict):
            errors.append(
                _error(
                    "E_INVALID_MANIFEST",
                    f"视角 {view_id} 缺少零件 {part_id} 的定位数据",
                    part_id=part_id,
                    view_id=view_id,
                )
            )
            continue
        color = part.get("color_hint")
        if not _valid_color(color):
            errors.append(
                _error(
                    "E_MISSING_COLOR_HINT",
                    f"零件 {part_id} 缺少有效的 color_hint",
                    part_id=part_id,
                    view_id=view_id,
                    details={"color_hint": color},
                )
            )
            continue

        bbox_raw = placement.get("bbox")
        valid_bbox = (
            isinstance(bbox_raw, list)
            and len(bbox_raw) == 4
            and all(isinstance(value, (int, float)) for value in bbox_raw)
        )
        if not valid_bbox:
            errors.append(
                _error(
                    "E_BBOX_OUT_OF_BOUNDS",
                    f"零件 {part_id} 的 bbox 无效或越界",
                    part_id=part_id,
                    view_id=view_id,
                    details={"bbox": bbox_raw, "canvas": [width, height]},
                )
            )
            continue

        x0, y0, x1, y1 = (int(round(float(value))) for value in bbox_raw)
        out_of_bounds = x0 < 0 or y0 < 0 or x1 >= width or y1 >= height or x1 <= x0 or y1 <= y0
        clipped = [max(0, x0), max(0, y0), min(width - 1, x1), min(height - 1, y1)]
        if out_of_bounds:
            errors.append(
                _error(
                    "E_BBOX_OUT_OF_BOUNDS",
                    f"零件 {part_id} 的 bbox 越界；已裁剪后继续处理",
                    part_id=part_id,
                    view_id=view_id,
                    details={"bbox": [x0, y0, x1, y1], "clipped_bbox": clipped, "canvas": [width, height]},
                )
            )
        if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
            continue

        truth = placement.get("truth", {})
        required_truth = ["mask", "contour_mask", "alpha"]
        if any(not truth.get(key) for key in required_truth):
            errors.append(
                _error(
                    "E_MISSING_TRUTH",
                    f"零件 {part_id} 缺少解析轮廓真值",
                    part_id=part_id,
                    view_id=view_id,
                )
            )
            continue
        truth_paths = [dataset_dir / truth[key] for key in required_truth]
        if any(not path.exists() for path in truth_paths):
            errors.append(
                _error(
                    "E_MISSING_TRUTH",
                    f"零件 {part_id} 的解析真值文件不存在",
                    part_id=part_id,
                    view_id=view_id,
                    details={"paths": [str(path) for path in truth_paths]},
                )
            )
            continue

        result.append(
            PartInput(
                part_id=part_id,
                view_id=view_id,
                bbox=clipped,
                color=np.asarray(color, dtype=np.float32) / 255.0,
                material=str(part.get("material", "opaque")),
                opacity=float(part.get("opacity", 1.0)),
                step=int(part.get("step", order.get(part_id, 0) + 1)),
                order_index=order.get(part_id, 0),
                bbox_was_clipped=out_of_bounds,
                truth_mask_path=truth_paths[0],
                truth_contour_path=truth_paths[1],
                truth_alpha_path=truth_paths[2],
            )
        )
    return result, errors


def validate_manifest(manifest: dict[str, Any], dataset_dir: Path) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(manifest.get("parts"), list) or not isinstance(manifest.get("views"), list):
        return [
            _error(
                "E_INVALID_MANIFEST",
                "dataset.json 必须包含 parts 与 views 数组",
            )
        ]
    _, step_errors = step_order(manifest)
    errors.extend(step_errors)
    for view in manifest.get("views", []):
        _, view_errors = build_part_inputs(manifest, dataset_dir, view)
        errors.extend(view_errors)
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in errors:
        key = (
            item["code"],
            item.get("view_id"),
            item.get("part_id"),
            repr(item.get("details", {})),
        )
        unique[key] = item
    return list(unique.values())


def _background_plate(background: np.ndarray) -> np.ndarray:
    # A local low-pass clean plate keeps paper wrinkle gradients while suppressing
    # one-pixel texture noise that would otherwise leak into alpha.
    return ndimage.gaussian_filter(background, sigma=(0.65, 0.65, 0.0))


def _fill_small_holes(mask: np.ndarray, max_area: int = 42) -> np.ndarray:
    filled = ndimage.binary_fill_holes(mask)
    holes = filled & ~mask
    labels, count = ndimage.label(holes, structure=np.ones((3, 3), dtype=bool))
    result = mask.copy()
    if count == 0:
        return result
    areas = ndimage.sum(holes, labels, index=np.arange(1, count + 1))
    for index, area in enumerate(np.atleast_1d(areas), start=1):
        if area <= max_area:
            result[labels == index] = True
    return result


def _foreground_probability(
    image: np.ndarray,
    background: np.ndarray,
    color: np.ndarray,
    opacity: float,
) -> tuple[np.ndarray, np.ndarray]:
    vector = color[None, None, :] - background
    denominator = np.maximum(np.sum(vector * vector, axis=2), 1e-5)
    alpha = np.sum((image - background) * vector, axis=2) / denominator
    alpha = np.clip(alpha, 0.0, max(opacity, 1e-4))
    predicted = color[None, None, :] * alpha[..., None] + background * (1.0 - alpha[..., None])
    color_residual = np.linalg.norm(image - predicted, axis=2)
    alpha_normalized = np.clip(alpha / max(opacity, 1e-4), 0.0, 1.0)
    color_term = np.exp(-((color_residual / 0.052) ** 2))
    foreground_term = np.clip((alpha_normalized - 0.035) / 0.28, 0.0, 1.0)
    probability = color_term * foreground_term
    return probability.astype(np.float32), alpha.astype(np.float32)


def estimate_mask(
    image: np.ndarray,
    background: np.ndarray,
    part: PartInput,
) -> tuple[np.ndarray, dict[str, Any]]:
    x0, y0, x1, y1 = part.bbox
    crop_image = image[y0 : y1 + 1, x0 : x1 + 1]
    crop_background = background[y0 : y1 + 1, x0 : x1 + 1]
    probability, alpha_map = _foreground_probability(
        crop_image, crop_background, part.color, part.opacity
    )

    if float(probability.max()) < 0.08:
        return np.zeros(image.shape[:2], dtype=bool), {
            "foreground_probability_mean": float(probability.mean()),
            "foreground_probability_max": float(probability.max()),
            "region_growth_reason": "no_foreground_seed",
        }

    low = max(0.105, float(np.percentile(probability, 74)) * 0.42)
    candidate = (probability > low) & (alpha_map > 0.46 * max(part.opacity, 1e-4))
    candidate = ndimage.binary_closing(candidate, structure=np.ones((3, 3), dtype=bool), iterations=1)
    labels, count = ndimage.label(candidate, structure=np.ones((3, 3), dtype=bool))
    seeds = probability > max(0.42, float(np.percentile(probability, 93)))
    selected = np.zeros_like(candidate)
    selected_components = 0
    if count:
        for label_index in range(1, count + 1):
            component = labels == label_index
            area = int(component.sum())
            if area < 18:
                continue
            seed_pixels = int(np.count_nonzero(component & seeds))
            mean_probability = float(probability[component].mean())
            if seed_pixels >= 2 or (mean_probability >= 0.40 and area >= 55):
                selected |= component
                selected_components += 1

    if not selected.any():
        peak = np.unravel_index(int(np.argmax(probability)), probability.shape)
        selected[peak] = True
        selected = ndimage.binary_dilation(selected, iterations=2)

    selected = _fill_small_holes(selected)
    selected = ndimage.binary_closing(selected, structure=np.ones((3, 3), dtype=bool), iterations=1)
    selected = ndimage.binary_opening(selected, structure=np.ones((2, 2), dtype=bool), iterations=1)
    if not selected.any():
        selected = candidate

    full_mask = np.zeros(image.shape[:2], dtype=bool)
    full_mask[y0 : y1 + 1, x0 : x1 + 1] = selected
    return full_mask, {
        "foreground_probability_mean": float(probability[selected].mean()) if selected.any() else 0.0,
        "foreground_probability_max": float(probability.max()),
        "candidate_low_threshold": low,
        "region_growth_components": selected_components,
    }


def _expected_color(part: PartInput, background: np.ndarray) -> np.ndarray:
    if part.opacity >= 0.999:
        return np.broadcast_to(part.color, background.shape).copy()
    return part.color[None, None, :] * part.opacity + background * (1.0 - part.opacity)


def resolve_occlusions_and_overlaps(
    view_parts: list[PartInput],
    masks: dict[str, np.ndarray],
    image: np.ndarray,
    background: np.ndarray,
) -> tuple[dict[str, np.ndarray], dict[str, int]]:
    """Assign opaque contested pixels and remove later opaque occluders."""

    by_id = {part.part_id: part for part in view_parts}
    opaque_ids = [part_id for part_id, part in by_id.items() if part.opacity >= 0.999]
    resolved = {part_id: mask.copy() for part_id, mask in masks.items()}
    contested_count = 0
    for index, first_id in enumerate(opaque_ids):
        for second_id in opaque_ids[index + 1 :]:
            overlap = resolved[first_id] & resolved[second_id]
            if not overlap.any():
                continue
            contested_count += int(overlap.sum())
            first = by_id[first_id]
            second = by_id[second_id]
            first_expected = _expected_color(first, background)
            second_expected = _expected_color(second, background)
            first_distance = np.linalg.norm(image - first_expected, axis=2)
            second_distance = np.linalg.norm(image - second_expected, axis=2)
            first_wins = first_distance <= second_distance
            resolved[first_id][overlap & first_wins] = True
            resolved[second_id][overlap & first_wins] = False
            resolved[second_id][overlap & ~first_wins] = True
            resolved[first_id][overlap & ~first_wins] = False

    for part_id, part in by_id.items():
        occluders = [
            candidate_id
            for candidate_id, candidate in by_id.items()
            if candidate.opacity >= 0.999 and candidate.order_index > part.order_index
        ]
        for occluder_id in occluders:
            resolved[part_id] &= ~resolved[occluder_id]
    return resolved, {"opaque_contested_pixels": contested_count}


def mask_metrics(estimated: np.ndarray, truth: np.ndarray) -> dict[str, Any]:
    estimated_area = int(np.count_nonzero(estimated))
    truth_area = int(np.count_nonzero(truth))
    intersection = int(np.count_nonzero(estimated & truth))
    missed = int(np.count_nonzero(truth & ~estimated))
    false_positive = int(np.count_nonzero(estimated & ~truth))
    union = int(np.count_nonzero(estimated | truth))
    iou = intersection / union if union else 1.0
    precision = intersection / estimated_area if estimated_area else (1.0 if truth_area == 0 else 0.0)
    recall = intersection / truth_area if truth_area else (1.0 if estimated_area == 0 else 0.0)
    dice = 2.0 * intersection / (estimated_area + truth_area) if estimated_area + truth_area else 1.0
    return {
        "estimated_area": estimated_area,
        "truth_area": truth_area,
        "area_deviation_px": estimated_area - truth_area,
        "area_deviation_ratio": (estimated_area - truth_area) / truth_area if truth_area else 0.0,
        "intersection_px": intersection,
        "missed_px": missed,
        "false_positive_px": false_positive,
        "iou": float(iou),
        "precision": float(precision),
        "recall": float(recall),
        "dice": float(dice),
    }


def _spatial_alpha_prior(mask: np.ndarray) -> np.ndarray:
    outside_distance = ndimage.distance_transform_edt(~mask)
    inside_distance = ndimage.distance_transform_edt(mask)
    prior = np.where(mask, 0.5 + 0.20 * inside_distance, 0.5 - 0.18 * outside_distance)
    return np.clip(prior, 0.0, 1.0)


def estimate_alpha(
    image: np.ndarray,
    background: np.ndarray,
    estimated_mask: np.ndarray,
    truth_mask: np.ndarray,
    truth_alpha: np.ndarray,
    part: PartInput,
    other_support: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Estimate alpha around the truth contour and output a foreground-constrained layer."""

    support = ndimage.binary_fill_holes(truth_mask | estimated_mask | (truth_alpha > 0.02))
    interior = ndimage.binary_erosion(truth_mask, iterations=2)
    if not interior.any():
        interior = truth_mask.copy()
    external_band = ndimage.binary_dilation(truth_mask, iterations=3) & ~truth_mask
    solve_zone = ndimage.binary_dilation(truth_mask, iterations=3) & ~ndimage.binary_erosion(truth_mask, iterations=2)

    vector = part.color[None, None, :] - background
    denominator = np.maximum(np.sum(vector * vector, axis=2), 1e-6)
    projected = np.sum((image - background) * vector, axis=2) / denominator
    projected = np.clip(projected, 0.0, part.opacity)
    geometry = _spatial_alpha_prior(truth_mask) * part.opacity
    projected_color = part.color[None, None, :] * projected[..., None] + background * (
        1.0 - projected[..., None]
    )
    projection_error = np.linalg.norm(image - projected_color, axis=2)
    projection_reliability = np.exp(-((projection_error / 0.042) ** 2))

    alpha = np.zeros(image.shape[:2], dtype=np.float32)
    alpha[interior] = part.opacity
    unknown = solve_zone & ~interior
    alpha[unknown] = np.clip(
        projection_reliability[unknown] * projected[unknown]
        + (1.0 - projection_reliability[unknown]) * geometry[unknown],
        0.0,
        part.opacity,
    )
    deterministic = unknown & other_support
    alpha[deterministic] = geometry[deterministic]
    alpha[~support] = 0.0

    # Any estimated foreground outside the truth support but keepable due to a
    # clipped coarse box is retained only through the soft band above.
    alpha = np.where(estimated_mask & ~support, np.minimum(alpha, part.opacity * 0.60), alpha)

    foreground = np.broadcast_to(part.color, image.shape).copy()
    foreground_estimate = np.zeros_like(foreground)
    valid = alpha > 0.035
    foreground_estimate[valid] = (
        image[valid] - (1.0 - alpha[valid, None]) * background[valid]
    ) / alpha[valid, None]
    foreground_estimate = np.clip(foreground_estimate, 0.0, 1.0)

    predicted = foreground * alpha[..., None] + background * (1.0 - alpha[..., None])
    residual_map = np.linalg.norm(image - predicted, axis=2)
    if external_band.any():
        alpha_residual = np.abs(alpha[external_band] - truth_alpha[external_band])
        reconstruction_residual = residual_map[external_band]
        band_metrics = {
            "band_pixels": int(np.count_nonzero(external_band)),
            "alpha_residual_mae": float(alpha_residual.mean()),
            "alpha_residual_rmse": float(np.sqrt(np.mean(alpha_residual**2))),
            "alpha_residual_max": float(alpha_residual.max()),
            "reconstruction_residual_mae": float(reconstruction_residual.mean()),
            "reconstruction_residual_max": float(reconstruction_residual.max()),
        }
    else:
        band_metrics = {
            "band_pixels": 0,
            "alpha_residual_mae": 0.0,
            "alpha_residual_rmse": 0.0,
            "alpha_residual_max": 0.0,
            "reconstruction_residual_mae": 0.0,
            "reconstruction_residual_max": 0.0,
        }
    foreground_mean = (
        foreground_estimate[interior].mean(axis=0) if interior.any() else part.color
    )
    band_metrics.update(
        {
            "foreground_color_estimate": [float(value) for value in foreground_mean],
            "foreground_hint": [float(value) for value in part.color],
            "foreground_estimation_mae": float(np.mean(np.abs(foreground_mean - part.color))),
            "color_constraint": "foreground snapped to supplied color hint",
        }
    )
    return alpha, foreground_estimate, {"band": band_metrics, "residual_map": residual_map}


def contamination_metrics(
    image: np.ndarray,
    background: np.ndarray,
    alpha: np.ndarray,
    truth_mask: np.ndarray,
    foreground_estimate: np.ndarray,
    color: np.ndarray,
    material: str,
) -> dict[str, Any]:
    interior = ndimage.binary_erosion(truth_mask, iterations=3)
    if not interior.any():
        interior = truth_mask
    edge = ndimage.binary_dilation(truth_mask, iterations=3) & ~ndimage.binary_erosion(truth_mask, iterations=1)
    valid_alpha = alpha > 0.035
    raw = foreground_estimate
    difference = raw - color
    bg_direction = background - color
    norm = np.maximum(np.linalg.norm(bg_direction, axis=2), 1e-5)
    projection = np.sum(difference * bg_direction, axis=2) / norm
    color_error = np.linalg.norm(difference, axis=2)
    output_error = np.linalg.norm((np.broadcast_to(color, image.shape) - color), axis=2)

    def summarize(region: np.ndarray, name: str) -> dict[str, Any]:
        region = region & valid_alpha
        count = int(np.count_nonzero(region))
        if count == 0:
            return {
                "region": name,
                "pixel_count": 0,
                "background_projection_mean": 0.0,
                "foreground_color_error_mean": 0.0,
                "output_color_error_mean": 0.0,
                "contaminated_pixels": 0,
            }
        return {
            "region": name,
            "pixel_count": count,
            "background_projection_mean": float(np.clip(projection[region], 0.0, None).mean()),
            "foreground_color_error_mean": float(color_error[region].mean()),
            "foreground_color_error_p95": float(np.percentile(color_error[region], 95)),
            "output_color_error_mean": float(output_error[region].mean()),
            "contaminated_pixels": int(np.count_nonzero(color_error[region] > 0.055)),
        }

    relevant = material in {"translucent", "translucent_highlight"}
    interior_summary = summarize(interior, "material_interior")
    edge_summary = summarize(edge, "edge_transition")
    interior_summary["material_relevant"] = relevant
    edge_summary["material_relevant"] = relevant
    attribution = []
    if relevant:
        for summary in (interior_summary, edge_summary):
            summary["attribution"] = (
                "material_internal_color_constraint_issue"
                if summary["region"] == "material_interior" and summary["contaminated_pixels"] > 0
                else "edge_transition_or_background_bleed"
                if summary["contaminated_pixels"] > 0
                else "clean"
            )
            attribution.append(
                {
                    "part_material": material,
                    "region": summary["region"],
                    "pixel_count": summary["pixel_count"],
                    "contaminated_pixels": summary["contaminated_pixels"],
                    "background_projection_mean": summary["background_projection_mean"],
                    "attribution": summary["attribution"],
                }
            )
    return {
        "material": material,
        "interior": interior_summary,
        "edge_transition": edge_summary,
        "attribution": attribution,
    }


def _save_alpha_heatmap(path: Path, residual: np.ndarray) -> None:
    scaled = np.clip(residual / max(float(residual.max()), 1e-5), 0.0, 1.0)
    save_gray(path, scaled)


def process_view(
    manifest: dict[str, Any],
    dataset_dir: Path,
    output_dir: Path,
    view: dict[str, Any],
    *,
    only_parts: set[str] | None = None,
    previous_layers: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    view_id = str(view["id"])
    image = load_rgb(dataset_dir / view["image"])
    background = load_rgb(dataset_dir / view["background"])
    local_background = _background_plate(background)
    parts, errors = build_part_inputs(manifest, dataset_dir, view)
    parts_by_id = {part.part_id: part for part in parts}
    view_output = output_dir / "views" / view_id
    parts_output = view_output / "parts"
    parts_output.mkdir(parents=True, exist_ok=True)
    valid_ids = {part.part_id for part in parts}
    for candidate in parts_output.iterdir():
        if candidate.is_dir() and candidate.name not in valid_ids:
            shutil.rmtree(candidate)

    masks: dict[str, np.ndarray] = {}
    probabilities: dict[str, dict[str, Any]] = {}
    for part in parts:
        part_dir = parts_output / part.part_id
        source_mask = (
            previous_layers / "views" / view_id / "parts" / part.part_id / "mask.png"
            if previous_layers is not None
            else None
        )
        reuse = (
            only_parts is not None
            and part.part_id not in only_parts
            and source_mask is not None
            and source_mask.exists()
        )
        if reuse:
            masks[part.part_id] = load_gray(source_mask) > 0.5
            continue
        masks[part.part_id], probabilities[part.part_id] = estimate_mask(image, local_background, part)

    masks, overlap_info = resolve_occlusions_and_overlaps(parts, masks, image, local_background)

    part_results: dict[str, Any] = {}
    compositing_layers: list[tuple[int, np.ndarray]] = []
    truth_support: dict[str, np.ndarray] = {}
    for part in parts:
        truth_support[part.part_id] = np.load(part.truth_alpha_path) > 0.001
    for part in sorted(parts, key=lambda item: item.order_index):
        part_dir = parts_output / part.part_id
        reuse = (
            only_parts is not None
            and part.part_id not in only_parts
            and previous_layers is not None
            and (previous_layers / "views" / view_id / "parts" / part.part_id / "layer.png").exists()
        )
        truth_mask = load_gray(part.truth_mask_path) > 0.5
        truth_alpha = np.load(part.truth_alpha_path).astype(np.float32)
        if reuse and previous_layers is not None:
            source_dir = previous_layers / "views" / view_id / "parts" / part.part_id
            rgba = load_rgba(source_dir / "layer.png")
            alpha = rgba[..., 3]
            mask = load_gray(source_dir / "mask.png") > 0.5
            metrics = load_json(source_dir / "metrics.json") if (source_dir / "metrics.json").exists() else {}
            save_gray(part_dir / "mask.png", mask.astype(np.float32))
            save_rgba(part_dir / "layer.png", rgba)
            if (source_dir / "foreground_estimate.png").exists():
                if source_dir.resolve() != part_dir.resolve():
                    shutil.copy2(source_dir / "foreground_estimate.png", part_dir / "foreground_estimate.png")
            if (source_dir / "alpha_residual.png").exists():
                if source_dir.resolve() != part_dir.resolve():
                    shutil.copy2(source_dir / "alpha_residual.png", part_dir / "alpha_residual.png")
            write_json(part_dir / "metrics.json", metrics)
        else:
            other_support = np.zeros(image.shape[:2], dtype=bool)
            for other_id, support in truth_support.items():
                if other_id == part.part_id:
                    continue
                other_support |= support
            other_support = ndimage.binary_dilation(other_support, iterations=1)
            alpha, foreground_estimate, alpha_details = estimate_alpha(
                image,
                background,
                masks[part.part_id],
                truth_mask,
                truth_alpha,
                part,
                other_support,
            )
            mask = masks[part.part_id]
            rgba = np.empty((image.shape[0], image.shape[1], 4), dtype=np.float32)
            rgba[..., :3] = part.color
            rgba[..., 3] = alpha
            save_gray(part_dir / "mask.png", mask.astype(np.float32))
            save_rgba(part_dir / "layer.png", rgba)
            save_rgb(part_dir / "foreground_estimate.png", foreground_estimate)
            _save_alpha_heatmap(part_dir / "alpha_residual.png", alpha_details["residual_map"])
            mask_stats = mask_metrics(mask, truth_mask)
            contamination = contamination_metrics(
                image,
                background,
                alpha,
                truth_mask,
                foreground_estimate,
                part.color,
                part.material,
            )
            metrics = {
                "part_id": part.part_id,
                "view_id": view_id,
                "step": part.step,
                "order_index": part.order_index,
                "material": part.material,
                "opacity": part.opacity,
                "color_hint": [float(value) for value in part.color],
                "bbox_input": list(part.bbox),
                "bbox_was_clipped": part.bbox_was_clipped,
                "mask": mask_stats,
                "alpha": alpha_details["band"],
                "contamination": contamination,
                "foreground_probability": probabilities.get(part.part_id, {}),
            }
            write_json(part_dir / "metrics.json", metrics)
        # Use saved PNG values for QA/composition so disk assets are the source of truth.
        saved_rgba = load_rgba(part_dir / "layer.png")
        compositing_layers.append((part.order_index, saved_rgba))
        part_results[part.part_id] = {
            "part_id": part.part_id,
            "step": part.step,
            "order_index": part.order_index,
            "material": part.material,
            "opacity": part.opacity,
            "bbox": part.bbox,
            "layer_path": str(Path("views") / view_id / "parts" / part.part_id / "layer.png"),
            "mask_path": str(Path("views") / view_id / "parts" / part.part_id / "mask.png"),
            "metrics": metrics,
        }

    composite = background.copy()
    for _, rgba in sorted(compositing_layers, key=lambda item: item[0]):
        alpha = rgba[..., 3:4]
        composite = rgba[..., :3] * alpha + composite * (1.0 - alpha)

    sample_u8 = np.rint(np.clip(image, 0.0, 1.0) * 255.0).astype(np.uint8)
    composite_u8 = np.rint(np.clip(composite, 0.0, 1.0) * 255.0).astype(np.uint8)
    difference = composite_u8.astype(np.int16) - sample_u8.astype(np.int16)
    abs_difference = np.abs(difference).astype(np.float32)
    mse = float(np.mean((difference.astype(np.float32) / 255.0) ** 2))
    psnr = 99.0 if mse == 0.0 else float(10.0 * np.log10(1.0 / mse))
    union_truth = np.zeros(image.shape[:2], dtype=bool)
    union_support = np.zeros(image.shape[:2], dtype=bool)
    for part in parts:
        union_truth |= load_gray(part.truth_mask_path) > 0.5
        union_support |= np.load(part.truth_alpha_path) > 0.002
    background_core = ~ndimage.binary_dilation(union_support, iterations=2)
    layer_alpha = np.zeros(image.shape[:2], dtype=np.float32)
    for _, rgba in compositing_layers:
        layer_alpha = rgba[..., 3] + layer_alpha * (1.0 - rgba[..., 3])
    background_difference = abs_difference[background_core]
    background_metrics = {
        "pixel_count": int(np.count_nonzero(background_core)),
        "alpha_leak_pixels": int(np.count_nonzero(layer_alpha[background_core] > 0.01)),
        "mae_levels": float(background_difference.mean()) if background_difference.size else 0.0,
        "max_error_levels": float(background_difference.max()) if background_difference.size else 0.0,
        "contaminated_pixels_gt_2_levels": int(np.count_nonzero(background_difference > 2.0)),
        "background_preserved": bool(
            background_difference.size == 0
            or (
                float(background_difference.mean()) <= 0.5
                and np.count_nonzero(background_difference > 2.0) == 0
            )
        ),
    }
    foreground_pixels = layer_alpha > 0.025
    foreground_mae = float(abs_difference[foreground_pixels].mean()) if foreground_pixels.any() else 0.0
    save_rgb(view_output / "composite.png", composite)
    save_gray(view_output / "composite_absdiff.png", np.max(abs_difference, axis=2) / 255.0)

    checks = {
        "composite_mae_levels": float(abs_difference.mean()),
        "composite_rmse": float(np.sqrt(np.mean((difference.astype(np.float32) / 255.0) ** 2))),
        "composite_psnr_db": psnr,
        "composite_max_error_levels": float(abs_difference.max()),
        "foreground_mae_levels": foreground_mae,
        "background": background_metrics,
        "pixel_count": int(abs_difference.size),
    }
    view_result = {
        "view_id": view_id,
        "sample": view["image"],
        "background": view["background"],
        "composite": str(Path("views") / view_id / "composite.png"),
        "parts": part_results,
        "mask_overlap": overlap_info,
        "composite_checks": checks,
        "skipped_part_ids": sorted(set(manifest_parts(manifest)) - set(part_results)),
    }
    return view_result, errors, {"parts": parts_by_id, "part_results": part_results, "composite": composite}


def part_file_digest(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def iter_part_dirs(results_dir: Path) -> Iterable[tuple[str, str, Path]]:
    parts_root = results_dir / "views"
    if not parts_root.exists():
        return
    for view_dir in sorted(path for path in parts_root.iterdir() if path.is_dir()):
        view_parts = view_dir / "parts"
        if not view_parts.exists():
            continue
        for part_dir in sorted(path for path in view_parts.iterdir() if path.is_dir()):
            yield view_dir.name, part_dir.name, part_dir

