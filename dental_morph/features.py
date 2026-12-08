from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, UnidentifiedImageError

from dental_morph.common import (
    curvature_sequence,
    invert_homography,
    project_canonical_coverage,
    read_json,
    resample_polyline,
    stable_float,
    stable_point,
)


@dataclass
class ViewInput:
    view_id: str
    image_path: Path
    calibration_path: Path
    image: np.ndarray
    gray: np.ndarray
    calibration: dict[str, Any]
    homography: np.ndarray
    inverse_homography: np.ndarray


@dataclass
class Component:
    label: int
    area: int
    bbox: tuple[int, int, int, int]
    centroid: tuple[float, float]
    mask: np.ndarray = field(repr=False)


def _load_image(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()


def load_view_data(batch_dir: Path, manifest: dict[str, Any], view: dict[str, Any]) -> tuple[ViewInput | None, dict[str, Any] | None]:
    view_id = str(view.get("view_id", "UNKNOWN"))
    image_path = batch_dir / str(view.get("image", ""))
    calibration_path = batch_dir / str(view.get("calibration", ""))
    try:
        image = _load_image(image_path)
    except FileNotFoundError:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": f"image grid missing: {view.get('image')}",
        }
    except (UnidentifiedImageError, OSError, ValueError) as error:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": f"image grid unreadable: {type(error).__name__}: {error}",
        }
    try:
        calibration = read_json(calibration_path)
    except FileNotFoundError:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": f"calibration missing: {view.get('calibration')}",
        }
    except (OSError, ValueError) as error:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": f"calibration unreadable: {type(error).__name__}: {error}",
        }
    image_height, image_width = image.shape[:2]
    expected_width = int(calibration.get("image_width", -1))
    expected_height = int(calibration.get("image_height", -1))
    manifest_width = int(view.get("image_width", expected_width))
    manifest_height = int(view.get("image_height", expected_height))
    if expected_width != image_width or expected_height != image_height:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": (
                "calibration/image dimension mismatch: "
                f"calibration={expected_width}x{expected_height}, actual={image_width}x{image_height}"
            ),
        }
    if manifest_width != image_width or manifest_height != image_height:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": (
                "manifest/calibration image dimension mismatch: "
                f"manifest={manifest_width}x{manifest_height}, calibration={expected_width}x{expected_height}"
            ),
        }
    layout = manifest.get("layout", {})
    canonical_width = int(calibration.get("canonical_width", -1))
    canonical_height = int(calibration.get("canonical_height", -1))
    if canonical_width != int(layout.get("canonical_width", -1)) or canonical_height != int(layout.get("canonical_height", -1)):
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "canonical arch grid dimensions do not match the batch layout",
        }
    try:
        homography = np.asarray(calibration.get("homography"), dtype=float)
        inverse_homography = np.asarray(calibration.get("inverse_homography"), dtype=float)
    except (TypeError, ValueError):
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "homography is not a numeric 3x3 calibration grid",
        }
    if homography.shape != (3, 3) or inverse_homography.shape != (3, 3):
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "homography/inverse_homography must both be 3x3",
        }
    if not np.all(np.isfinite(homography)) or not np.all(np.isfinite(inverse_homography)):
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "homography contains non-finite values",
        }
    determinant = float(np.linalg.det(homography))
    if abs(determinant) < 1e-10:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "homography is singular",
        }
    recalculated_inverse = invert_homography(homography)
    inverse_error = float(np.max(np.abs(recalculated_inverse - inverse_homography)))
    if inverse_error > 0.003:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": f"calibration inverse homography is inconsistent (max error {inverse_error:.4f})",
        }
    visible_level = int(np.count_nonzero(np.max(image, axis=2) > 8))
    if visible_level < image_width * image_height * 0.01:
        return None, {
            "view_id": view_id,
            "code": "E_VIEW",
            "message": "pixel grid is missing or almost entirely black",
        }
    gray = np.mean(image.astype(float), axis=2)
    return (
        ViewInput(
            view_id=view_id,
            image_path=image_path,
            calibration_path=calibration_path,
            image=image,
            gray=gray,
            calibration=calibration,
            homography=homography,
            inverse_homography=inverse_homography,
        ),
        None,
    )


def tooth_pixel_mask(image: np.ndarray) -> np.ndarray:
    pixel_level = np.mean(image.astype(float), axis=2)
    red = image[..., 0].astype(float)
    green = image[..., 1].astype(float)
    blue = image[..., 2].astype(float)
    bright_enamel = (pixel_level > 108.0) & (red > 105.0)
    wear_facets = (blue > 135.0) & (blue > red + 18.0) & (green > 105.0)
    mask = bright_enamel | wear_facets
    return mask


def contact_pixel_mask(image: np.ndarray) -> np.ndarray:
    red = image[..., 0].astype(float)
    green = image[..., 1].astype(float)
    blue = image[..., 2].astype(float)
    return (blue > 140.0) & (blue > red + 24.0) & (green > 105.0)


def label_components(mask: np.ndarray, min_area: int = 1) -> list[Component]:
    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    if not np.any(binary):
        return []
    current_row_runs: list[tuple[int, int, int]] = []
    previous_row_runs: list[tuple[int, int, int]] = []
    stored_runs: list[tuple[int, int, int, int]] = []
    parent = [0]

    def find(label_value: int) -> int:
        while parent[label_value] != label_value:
            parent[label_value] = parent[parent[label_value]]
            label_value = parent[label_value]
        return label_value

    def union(first: int, second: int) -> None:
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            if first_root < second_root:
                parent[second_root] = first_root
            else:
                parent[first_root] = second_root

    for row_index in range(height):
        row = binary[row_index]
        padded = np.concatenate(([False], row, [False]))
        changes = np.flatnonzero(np.diff(padded.astype(np.int8)))
        starts = changes[0::2]
        ends = changes[1::2] - 1
        current_row_runs = []
        for start, end in zip(starts, ends, strict=True):
            overlapping = [
                previous_run
                for previous_run in previous_row_runs
                if start <= previous_run[1] and end >= previous_run[0]
            ]
            if overlapping:
                assigned_label = find(overlapping[0][2])
                for previous_run in overlapping[1:]:
                    union(assigned_label, previous_run[2])
            else:
                assigned_label = len(parent)
                parent.append(assigned_label)
            current_row_runs.append((int(start), int(end), assigned_label))
            stored_runs.append((row_index, int(start), int(end), assigned_label))
        previous_row_runs = current_row_runs

    roots = [find(label_value) for label_value in range(len(parent))]
    labels = np.zeros((height, width), dtype=np.int32)
    areas: dict[int, int] = {}
    bounds: dict[int, list[int]] = {}
    for row_index, start, end, provisional in stored_runs:
        root_label = roots[provisional]
        labels[row_index, start : end + 1] = root_label
        areas[root_label] = areas.get(root_label, 0) + end - start + 1
        if root_label not in bounds:
            bounds[root_label] = [row_index, row_index, start, end]
        else:
            current = bounds[root_label]
            current[0] = min(current[0], row_index)
            current[1] = max(current[1], row_index)
            current[2] = min(current[2], start)
            current[3] = max(current[3], end)
    components: list[Component] = []
    for label_value in sorted(areas):
        area = areas[label_value]
        if area < min_area:
            continue
        min_row, max_row, min_column, max_column = bounds[label_value]
        component_mask = labels == label_value
        row_values, column_values = np.nonzero(component_mask)
        centroid = (float(np.mean(column_values)), float(np.mean(row_values)))
        components.append(
            Component(
                label=label_value,
                area=int(area),
                bbox=(min_column, min_row, max_column, max_row),
                centroid=centroid,
                mask=component_mask,
            )
        )
    return components


def marching_squares_contour(mask: np.ndarray) -> np.ndarray:
    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    padded = np.pad(binary, ((0, 1), (0, 1)), constant_values=False)
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for row_index in range(height):
        for column_index in range(width):
            top_left = int(padded[row_index, column_index])
            top_right = int(padded[row_index, column_index + 1])
            bottom_right = int(padded[row_index + 1, column_index + 1])
            bottom_left = int(padded[row_index + 1, column_index])
            case = top_left * 8 + top_right * 4 + bottom_right * 2 + bottom_left
            top = (column_index + 0.5, float(row_index))
            right = (float(column_index + 1), row_index + 0.5)
            bottom = (column_index + 0.5, float(row_index + 1))
            left = (float(column_index), row_index + 0.5)
            if case == 1:
                segments.append((left, bottom))
            elif case == 2:
                segments.append((bottom, right))
            elif case == 3:
                segments.append((left, right))
            elif case == 4:
                segments.append((right, top))
            elif case == 5:
                segments.append((right, top))
                segments.append((left, bottom))
            elif case == 6:
                segments.append((bottom, top))
            elif case == 7:
                segments.append((left, top))
            elif case == 8:
                segments.append((top, left))
            elif case == 9:
                segments.append((top, right))
            elif case == 10:
                segments.append((top, right))
                segments.append((bottom, left))
            elif case == 11:
                segments.append((top, right))
            elif case == 12:
                segments.append((right, left))
            elif case == 13:
                segments.append((right, bottom))
            elif case == 14:
                segments.append((bottom, left))
    if not segments:
        return np.zeros((0, 2), dtype=float)
    adjacency: dict[tuple[float, float], list[tuple[tuple[float, float], int]]] = {}
    segment_vertices: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for segment_index, (first, second) in enumerate(segments):
        first_key = (round(first[0], 6), round(first[1], 6))
        second_key = (round(second[0], 6), round(second[1], 6))
        adjacency.setdefault(first_key, []).append((second_key, segment_index))
        adjacency.setdefault(second_key, []).append((first_key, segment_index))
        segment_vertices.append((first_key, second_key))
    visited: set[int] = set()
    paths: list[list[tuple[float, float]]] = []
    for segment_index in range(len(segments)):
        if segment_index in visited:
            continue
        first, second = segment_vertices[segment_index]
        path = [first, second]
        visited.add(segment_index)
        current = second
        previous = first
        while True:
            candidates = [
                (neighbor, neighbor_segment)
                for neighbor, neighbor_segment in adjacency[current]
                if neighbor_segment not in visited
            ]
            if not candidates:
                break
            next_neighbor, next_segment = min(
                candidates,
                key=lambda item: (
                    item[1],
                    (item[0][0] - previous[0]) ** 2 + (item[0][1] - previous[1]) ** 2,
                ),
            )
            visited.add(next_segment)
            path.append(next_neighbor)
            previous = current
            current = next_neighbor
            if current == path[0] or len(path) > len(segments) + 2:
                break
        paths.append(path)
    if not paths:
        return np.zeros((0, 2), dtype=float)
    best_path = max(paths, key=lambda item: float(np.sum(np.linalg.norm(np.diff(np.asarray(item), axis=0), axis=1))))
    result = np.asarray(best_path, dtype=float)
    return result + 0.5


def _texture_statistics(gray: np.ndarray, points: np.ndarray) -> np.ndarray:
    height, width = gray.shape
    statistics = np.zeros((len(points), 3), dtype=float)
    for index, point in enumerate(points):
        center_x = int(round(point[0] - 0.5))
        center_y = int(round(point[1] - 0.5))
        x_start = max(0, center_x - 4)
        x_end = min(width, center_x + 5)
        y_start = max(0, center_y - 4)
        y_end = min(height, center_y + 5)
        patch = gray[y_start:y_end, x_start:x_end]
        if patch.size == 0:
            continue
        statistics[index, 0] = float(np.mean(patch))
        statistics[index, 1] = float(np.std(patch))
        if patch.shape[0] >= 2 and patch.shape[1] >= 2:
            gradient_y, gradient_x = np.gradient(patch)
            statistics[index, 2] = float(np.mean(np.abs(gradient_x)) + np.mean(np.abs(gradient_y)))
    return statistics


def _pixel_to_canonical(inverse_homography: np.ndarray, point: Sequence[float]) -> tuple[float, float]:
    homogeneous = np.asarray([point[0], point[1], 1.0], dtype=float)
    mapped = inverse_homography @ homogeneous
    denominator = float(mapped[2])
    if abs(denominator) < 1e-12:
        return 0.0, 0.0
    return float(mapped[0] / denominator), float(mapped[1] / denominator)


def _nearest_slot(layout: dict[str, Any], canonical_x: float, canonical_y: float) -> dict[str, Any]:
    slots = layout["slots"]
    best_slot = slots[0]
    best_distance = math.inf
    nominal_top, nominal_bottom = layout.get("nominal_crown_y", [132.0, 414.0])
    for slot in slots:
        center_x = float(slot["center_x"])
        center_y = (float(nominal_top) + float(nominal_bottom)) / 2.0
        distance = (canonical_x - center_x) ** 2 + 0.18 * (canonical_y - center_y) ** 2
        if distance < best_distance:
            best_distance = distance
            best_slot = slot
    return best_slot


def _component_confidence(component: Component, view: ViewInput, tooth_mask: np.ndarray) -> float:
    image_height, image_width = tooth_mask.shape
    min_column, min_row, max_column, max_row = component.bbox
    edge_margin = min(min_column, min_row, image_width - max_column - 1, image_height - max_row - 1)
    area_score = min(1.0, component.area / 2600.0)
    margin_score = min(1.0, max(0.0, edge_margin) / 7.0)
    bounding = component.mask
    contrast = float(np.mean(view.gray[bounding])) - float(
        np.mean(view.gray[max(0, min_row - 3) : min(image_height, max_row + 4), max(0, min_column - 3) : min(image_width, max_column + 4)])
    )
    contrast_score = min(1.0, max(0.0, contrast) / 95.0)
    confidence = 0.52 * area_score + 0.28 * margin_score + 0.20 * contrast_score
    return stable_float(min(0.99, max(0.08, confidence)), 6)


def _build_feature_points(
    view: ViewInput,
    points: np.ndarray,
    *,
    feature_type: str,
    tooth_id: str,
    side: str | None,
    closed: bool,
    confidence: float,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    curvature = curvature_sequence(points, closed=closed)
    statistics = _texture_statistics(view.gray, points)
    features = []
    for index, point in enumerate(points):
        canonical_x, canonical_y = _pixel_to_canonical(view.inverse_homography, point)
        features.append(
            {
                "feature_type": feature_type,
                "tooth_id": tooth_id,
                "side": side,
                "sequence_index": index,
                "image_x": stable_float(point[0], 4),
                "image_y": stable_float(point[1], 4),
                "arch_x": stable_float(canonical_x, 4),
                "arch_y": stable_float(canonical_y, 4),
                "curvature": stable_float(curvature[index], 6),
                "texture_mean": stable_float(statistics[index, 0], 5),
                "texture_std": stable_float(statistics[index, 1], 5),
                "texture_gradient": stable_float(statistics[index, 2], 5),
                "confidence": stable_float(confidence, 6),
            }
        )
    return features, curvature


def _profile_points(component: Component, side: str, inset: int = 6) -> np.ndarray:
    min_column, min_row, max_column, max_row = component.bbox
    row_start = min_row + inset
    row_end = max_row - inset
    if row_end <= row_start:
        row_start = min_row
        row_end = max_row
    points = []
    for row_index in range(row_start, row_end + 1):
        row = component.mask[row_index]
        columns = np.flatnonzero(row)
        if len(columns) == 0:
            continue
        if side == "left":
            column_index = int(columns[0])
        else:
            column_index = int(columns[-1])
        points.append([column_index + 0.5, row_index + 0.5])
    return np.asarray(points, dtype=float)


def _silhouette_contour(component: Component) -> np.ndarray:
    min_column, min_row, max_column, max_row = component.bbox
    left_points = []
    right_points = []
    for row_index in range(min_row, max_row + 1):
        columns = np.flatnonzero(component.mask[row_index])
        if len(columns) == 0:
            continue
        left_points.append([float(columns[0]) + 0.5, float(row_index) + 0.5])
        right_points.append([float(columns[-1]) + 0.5, float(row_index) + 0.5])
    contour = left_points + list(reversed(right_points))
    deduplicated = []
    for point in contour:
        if deduplicated and point[0] == deduplicated[-1][0] and point[1] == deduplicated[-1][1]:
            continue
        deduplicated.append(point)
    return np.asarray(deduplicated, dtype=float)


def extract_view_features(
    batch_dir: Path,
    manifest: dict[str, Any],
    view: ViewInput,
) -> dict[str, Any]:
    layout = manifest["layout"]
    tooth_mask = tooth_pixel_mask(view.image)
    contact_mask = contact_pixel_mask(view.image)
    components = label_components(tooth_mask, min_area=220)
    selected_components: dict[str, Component] = {}
    component_candidates: list[dict[str, Any]] = []
    for component in components:
        min_column, min_row, max_column, max_row = component.bbox
        if max_column - min_column < 9 or max_row - min_row < 23:
            continue
        canonical_x, canonical_y = _pixel_to_canonical(view.inverse_homography, component.centroid)
        slot = _nearest_slot(layout, canonical_x, canonical_y)
        component_candidates.append(
            {
                "slot_index": slot["slot_index"],
                "tooth_id": slot["tooth_id"],
                "canonical_centroid": [canonical_x, canonical_y],
                "area": component.area,
            }
        )
        existing = selected_components.get(slot["tooth_id"])
        if existing is None or component.area > existing.area:
            selected_components[slot["tooth_id"]] = component

    all_features: list[dict[str, Any]] = []
    tooth_summaries: list[dict[str, Any]] = []
    for tooth_id, component in sorted(selected_components.items()):
        confidence = _component_confidence(component, view, tooth_mask)
        contour = _silhouette_contour(component)
        if len(contour) >= 8:
            contour = resample_polyline(contour, 64, closed=True)
            contour_features, _ = _build_feature_points(
                view,
                contour,
                feature_type="outer",
                tooth_id=tooth_id,
                side=None,
                closed=True,
                confidence=confidence,
            )
            all_features.extend(contour_features)
        for side in ("left", "right"):
            profile = _profile_points(component, side)
            if len(profile) < 3:
                continue
            profile = resample_polyline(profile, 21, closed=False)
            profile_features, _ = _build_feature_points(
                view,
                profile,
                feature_type="proximal",
                tooth_id=tooth_id,
                side=side,
                closed=False,
                confidence=max(0.08, confidence - 0.025),
            )
            all_features.extend(profile_features)
        canonical_x, canonical_y = _pixel_to_canonical(view.inverse_homography, component.centroid)
        tooth_summaries.append(
            {
                "tooth_id": tooth_id,
                "area": component.area,
                "bbox": list(map(int, component.bbox)),
                "canonical_centroid": stable_point([canonical_x, canonical_y]),
                "confidence": confidence,
            }
        )

    contact_components = label_components(contact_mask, min_area=4)
    contact_features: list[dict[str, Any]] = []
    for component in contact_components:
        if component.area > 320:
            continue
        centroid = (component.centroid[0] + 0.5, component.centroid[1] + 0.5)
        canonical_x, canonical_y = _pixel_to_canonical(view.inverse_homography, centroid)
        slot = _nearest_slot(layout, canonical_x, canonical_y)
        contact_confidence = min(0.99, 0.45 + min(0.5, component.area / 35.0))
        curvature = 0.0
        statistics = _texture_statistics(view.gray, np.asarray([centroid]))
        contact_features.append(
            {
                "feature_type": "contact",
                "tooth_id": slot["tooth_id"],
                "side": None,
                "sequence_index": len(contact_features),
                "image_x": stable_float(centroid[0], 4),
                "image_y": stable_float(centroid[1], 4),
                "arch_x": stable_float(canonical_x, 4),
                "arch_y": stable_float(canonical_y, 4),
                "curvature": curvature,
                "texture_mean": stable_float(statistics[0, 0], 5),
                "texture_std": stable_float(statistics[0, 1], 5),
                "texture_gradient": stable_float(statistics[0, 2], 5),
                "confidence": stable_float(contact_confidence, 6),
            }
        )
    all_features.extend(contact_features)
    feature_counts = {
        "outer": sum(1 for feature in all_features if feature["feature_type"] == "outer"),
        "proximal": sum(1 for feature in all_features if feature["feature_type"] == "proximal"),
        "contact": sum(1 for feature in all_features if feature["feature_type"] == "contact"),
    }
    return {
        "view_id": view.view_id,
        "features": all_features,
        "contacts": contact_features,
        "teeth": tooth_summaries,
        "component_candidates": component_candidates,
        "feature_counts": feature_counts,
        "tooth_mask": tooth_mask,
        "contact_mask": contact_mask,
    }


def attach_canonical_coverage(
    view: ViewInput,
    image: np.ndarray,
    canonical_width: int,
    canonical_height: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    visible = np.max(image, axis=2) > 8
    coverage, projection_stats = project_canonical_coverage(
        view.homography,
        visible,
        canonical_width,
        canonical_height,
    )
    return coverage, {
        "visible_pixel_count": int(np.count_nonzero(visible)),
        "captured_pixel_count": projection_stats["projected_cell_count"],
        "canonical_coverage_pixel_count": int(np.count_nonzero(coverage)),
    }
