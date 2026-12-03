from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .constants import CLASS_CN, CLASSES, DEFAULT_MATCH_IOU
from .util import BusinessError, clamp, read_json, read_png


def _box_mean(values: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(values, radius, mode="edge")
    integral = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)), mode="constant")
    size = 2 * radius + 1
    height, width = values.shape
    total = (
        integral[size : size + height, size : size + width]
        - integral[:height, size : size + width]
        - integral[size : size + height, :width]
        + integral[:height, :width]
    )
    return total / float(size * size)


def _dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    result = mask.copy()
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    height, width = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            shifted = padded[
                radius + dy : radius + dy + height,
                radius + dx : radius + dx + width,
            ]
            result |= shifted
    return result


def _connected_components(mask: np.ndarray) -> list[np.ndarray]:
    height, width = mask.shape
    visited = np.zeros(mask.shape, dtype=bool)
    components: list[np.ndarray] = []
    for start_y in range(height):
        row = np.flatnonzero(mask[start_y] & ~visited[start_y])
        for start_x in row:
            start_x = int(start_x)
            if visited[start_y, start_x]:
                continue
            stack = [(start_y, start_x)]
            visited[start_y, start_x] = True
            pixels_y: list[int] = []
            pixels_x: list[int] = []
            while stack:
                y, x = stack.pop()
                pixels_y.append(y)
                pixels_x.append(x)
                for dy in (-1, 0, 1):
                    neighbor_y = y + dy
                    if neighbor_y < 0 or neighbor_y >= height:
                        continue
                    for dx in (-1, 0, 1):
                        if dy == 0 and dx == 0:
                            continue
                        neighbor_x = x + dx
                        if neighbor_x < 0 or neighbor_x >= width:
                            continue
                        if mask[neighbor_y, neighbor_x] and not visited[neighbor_y, neighbor_x]:
                            visited[neighbor_y, neighbor_x] = True
                            stack.append((neighbor_y, neighbor_x))
            components.append(
                np.array([pixels_y, pixels_x], dtype=np.int32).T
            )
    return components


def _extract_features(
    rgb: np.ndarray,
    component_pixels: np.ndarray,
    local_std: np.ndarray,
    local_redness: np.ndarray,
    local_brightness: np.ndarray,
    local_darkness: np.ndarray,
    padding: int,
) -> dict[str, float]:
    height, width, _ = rgb.shape
    ys = component_pixels[:, 0]
    xs = component_pixels[:, 1]
    x1 = max(0, int(xs.min()) - padding)
    y1 = max(0, int(ys.min()) - padding)
    x2 = min(width, int(xs.max() + 1) + padding)
    y2 = min(height, int(ys.max() + 1) + padding)
    ring_padding = padding + 5
    rx1 = max(0, x1 - ring_padding)
    ry1 = max(0, y1 - ring_padding)
    rx2 = min(width, x2 + ring_padding)
    ry2 = min(height, y2 + ring_padding)
    region_mask = np.zeros((height, width), dtype=bool)
    region_mask[ys, xs] = True
    ring_mask = np.zeros((height, width), dtype=bool)
    ring_mask[ry1:ry2, rx1:rx2] = True
    ring_mask &= ~region_mask
    if not ring_mask.any():
        ring_mask = ~region_mask
    component_rgb = rgb[region_mask]
    background_rgb = rgb[ring_mask]
    mean_rgb = component_rgb.mean(axis=0)
    background_mean = np.median(background_rgb, axis=0)
    color_offset = float(
        np.linalg.norm(mean_rgb - background_mean) / math.sqrt(3.0)
    )
    texture = float(local_std[region_mask].mean())
    pixel_count = int(component_pixels.shape[0])
    bbox_area = max(1, (x2 - x1) * (y2 - y1))
    compactness = float(pixel_count / bbox_area)
    mean_redness = float(local_redness[region_mask].mean())
    mean_brightness = float(local_brightness[region_mask].mean())
    mean_darkness = float(local_darkness[region_mask].mean())
    mean_gray = float(component_rgb.mean())
    return {
        "color_offset": color_offset,
        "texture_roughness": texture,
        "compactness": compactness,
        "mean_redness": mean_redness,
        "mean_brightness": mean_brightness,
        "mean_darkness": mean_darkness,
        "mean_gray": mean_gray,
        "component_area": float(pixel_count),
        "bbox_area": float(bbox_area),
    }


def _classify(features: dict[str, float]) -> str:
    color = clamp(features["color_offset"] / 0.32, 0.0, 1.0)
    texture = clamp(features["texture_roughness"] / 0.11, 0.0, 1.0)
    compactness = clamp(features["compactness"], 0.0, 1.0)
    redness = clamp(features["mean_redness"] / 0.13, 0.0, 1.0)
    brightness = clamp(features["mean_brightness"] / 0.09, 0.0, 1.0)
    darkness = clamp(features["mean_darkness"] / 0.08, 0.0, 1.0)
    rust_score = (
        0.43 * color
        + 0.22 * texture
        + 0.15 * compactness
        + 0.20 * redness
    )
    coating_score = (
        0.39 * color
        + 0.26 * texture
        + 0.12 * compactness
        + 0.23 * brightness
    )
    weld_score = (
        0.39 * color
        + 0.20 * texture
        + 0.18 * compactness
        + 0.23 * darkness
    )
    shadow_neck = clamp((0.30 - compactness) / 0.30, 0.0, 1.0)
    elongated_shadow = (
        0.40 * shadow_neck * darkness
        + 0.10 * shadow_neck * texture
    )
    rust_score += elongated_shadow
    scores = {
        "rust": rust_score,
        "coating_spall": coating_score,
        "weld_bead": weld_score,
    }
    return max(scores, key=scores.get)


def _initial_confidence(feature_class: str, features: dict[str, float]) -> float:
    color = clamp(features["color_offset"] / 0.32, 0.0, 1.0)
    texture = clamp(features["texture_roughness"] / 0.11, 0.0, 1.0)
    compactness = clamp(features["compactness"], 0.0, 1.0)
    weights = {
        "rust": (0.56, 0.27, 0.17),
        "coating_spall": (0.51, 0.33, 0.16),
        "weld_bead": (0.48, 0.27, 0.25),
    }[feature_class]
    quality = (
        weights[0] * color
        + weights[1] * texture
        + weights[2] * compactness
    )
    confidence = 0.50 + 0.47 * (quality ** 0.72)
    return float(clamp(confidence, 0.05, 0.985))


def detect_image(
    image_path: str | Path,
    image_id: str,
    min_area: int = 14,
) -> list[dict[str, Any]]:
    image = read_png(image_path)
    rgb = image.astype(np.float64) / 255.0
    height, width, _ = rgb.shape
    gray = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    local_mean = _box_mean(gray, 6)
    local_square_mean = _box_mean(gray * gray, 6)
    local_std = np.sqrt(np.maximum(local_square_mean - local_mean * local_mean, 0.0))
    redness = rgb[..., 0] - 0.5 * (rgb[..., 1] + rgb[..., 2])
    brightness = gray - local_mean
    darkness = local_mean - gray

    red_mask = (redness > 0.050) & (local_std > 0.020)
    dark_mask = (darkness > 0.050) & (redness < 0.040) & (local_std > 0.035)
    bright_mask = (brightness > 0.045) & (local_std > 0.025)
    candidate_mask = red_mask | dark_mask | bright_mask
    components = _connected_components(candidate_mask)
    components = [component for component in components if component.shape[0] >= min_area]
    components = _merge_nearby_components(components)

    raw_candidates: list[dict[str, Any]] = []
    for component in components:
        pixel_count = int(component.shape[0])
        if pixel_count < min_area:
            continue
        ys = component[:, 0]
        xs = component[:, 1]
        width_px = int(xs.max() - xs.min() + 1)
        height_px = int(ys.max() - ys.min() + 1)
        area_fraction = pixel_count / float(width * height)
        if area_fraction > 0.22:
            continue
        if height_px > 0.52 * height and width_px <= 4:
            continue
        if width_px > 0.52 * width and height_px <= 4:
            continue
        padding = int(round(1.5 + 0.04 * max(width_px, height_px)))
        features = _extract_features(
            rgb,
            component,
            local_std,
            redness,
            brightness,
            darkness,
            padding,
        )
        feature_class = _classify(features)
        confidence = _initial_confidence(feature_class, features)
        x1 = max(0, int(xs.min()) - padding)
        y1 = max(0, int(ys.min()) - padding)
        x2 = min(width, int(xs.max() + 1) + padding)
        y2 = min(height, int(ys.max() + 1) + padding)
        raw_candidates.append(
            {
                "image_id": image_id,
                "class": feature_class,
                "class_cn": CLASS_CN[feature_class],
                "bbox": [x1, y1, x2, y2],
                "initial_confidence": confidence,
                "features": {
                    "color_offset": features["color_offset"],
                    "texture_roughness": features["texture_roughness"],
                    "compactness": features["compactness"],
                    "mean_redness": features["mean_redness"],
                    "mean_brightness": features["mean_brightness"],
                    "mean_darkness": features["mean_darkness"],
                    "mean_gray": features["mean_gray"],
                },
                "component_area": pixel_count,
                "bbox_area": (x2 - x1) * (y2 - y1),
            }
        )

    selected: list[dict[str, Any]] = []
    for candidate in sorted(
        raw_candidates, key=lambda item: item["initial_confidence"], reverse=True
    ):
        duplicate = False
        for kept in selected:
            if kept["class"] != candidate["class"]:
                continue
            if _iou(candidate["bbox"], kept["bbox"]) >= 0.82:
                duplicate = True
                break
        if not duplicate:
            selected.append(candidate)
    selected.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    for index, candidate in enumerate(selected, start=1):
        candidate["candidate_id"] = f"{image_id}-c{index:03d}"
    return selected


def _merge_nearby_components(
    components: list[np.ndarray], gap: int = 5
) -> list[np.ndarray]:
    pending = sorted(components, key=lambda item: item.shape[0], reverse=True)
    groups: list[list[np.ndarray]] = []
    for component in pending:
        ys = component[:, 0]
        xs = component[:, 1]
        box = (int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1))
        joined = -1
        for index, group in enumerate(groups):
            all_pixels = np.vstack(group)
            gy = all_pixels[:, 0]
            gx = all_pixels[:, 1]
            group_box = (
                int(gx.min()),
                int(gy.min()),
                int(gx.max() + 1),
                int(gy.max() + 1),
            )
            if (
                box[2] + gap >= group_box[0]
                and group_box[2] + gap >= box[0]
                and box[3] + gap >= group_box[1]
                and group_box[3] + gap >= box[1]
            ):
                joined = index
                break
        if joined >= 0:
            groups[joined].append(component)
            changed = True
            while changed:
                changed = False
                merged_pixels = np.vstack(groups[joined])
                merged_box = (
                    int(merged_pixels[:, 1].min()),
                    int(merged_pixels[:, 0].min()),
                    int(merged_pixels[:, 1].max() + 1),
                    int(merged_pixels[:, 0].max() + 1),
                )
                for other_index in range(len(groups) - 1, -1, -1):
                    if other_index == joined:
                        continue
                    other = np.vstack(groups[other_index])
                    other_box = (
                        int(other[:, 1].min()),
                        int(other[:, 0].min()),
                        int(other[:, 1].max() + 1),
                        int(other[:, 0].max() + 1),
                    )
                    if (
                        merged_box[2] + gap >= other_box[0]
                        and other_box[2] + gap >= merged_box[0]
                        and merged_box[3] + gap >= other_box[1]
                        and other_box[3] + gap >= merged_box[1]
                    ):
                        groups[joined].extend(groups.pop(other_index))
                        if other_index < joined:
                            joined -= 1
                        changed = True
                        break
        else:
            groups.append([component])
    merged: list[np.ndarray] = []
    for group in groups:
        merged.append(np.vstack(group))
    return merged


def _iou(box_a: Iterable[float], box_b: Iterable[float]) -> float:
    from .util import box_iou

    return box_iou(list(box_a), list(box_b))


def group_candidates_by_class(
    candidates: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped = {class_name: [] for class_name in CLASSES}
    for candidate in candidates:
        grouped[candidate["class"]].append(candidate)
    return grouped


def annotate_matches(
    candidates: list[dict[str, Any]],
    annotation_by_image: dict[str, list[dict[str, Any]]],
    match_iou: float = DEFAULT_MATCH_IOU,
) -> list[dict[str, Any]]:
    from .util import best_match

    annotated: list[dict[str, Any]] = []
    for candidate in candidates:
        annotations = annotation_by_image.get(candidate["image_id"], [])
        match, iou = best_match(candidate["bbox"], annotations, candidate["class"])
        item = dict(candidate)
        item["matched_annotation_id"] = match["annotation_id"] if match else None
        item["match_iou"] = float(iou)
        item["is_correct"] = bool(match is not None and iou >= match_iou)
        annotated.append(item)
    return annotated


def detect_manifest_images(
    manifest_path: str | Path,
    data_root: str | Path,
    image_ids: list[str],
) -> list[dict[str, Any]]:
    manifest = read_json(manifest_path, "合成数据 manifest")
    records = {record["image_id"]: record for record in manifest.get("images", [])}
    missing = sorted(set(image_ids) - set(records))
    if missing:
        raise BusinessError(f"manifest 中缺少图像: {', '.join(missing)}")
    candidates: list[dict[str, Any]] = []
    for image_id in image_ids:
        record = records[image_id]
        image_path = Path(data_root) / record["image_path"]
        candidates.extend(detect_image(image_path, image_id))
    return candidates


def load_annotation_by_image(
    manifest_path: str | Path,
    data_root: str | Path,
    image_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    manifest = read_json(manifest_path, "合成数据 manifest")
    records = {record["image_id"]: record for record in manifest.get("images", [])}
    result: dict[str, list[dict[str, Any]]] = {}
    for image_id in image_ids:
        if image_id not in records:
            raise BusinessError(f"manifest 中缺少图像: {image_id}")
        label = read_json(
            Path(data_root) / records[image_id]["label_path"], "缺陷标注"
        )
        result[image_id] = label.get("annotations", [])
    return result
