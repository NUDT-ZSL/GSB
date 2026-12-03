"""Extract a compact main-vein and secondary-vein representation from a scan."""

from __future__ import annotations

from collections import deque
from typing import Any, Sequence

import numpy as np

from .skeleton import NEIGHBOR_OFFSETS, connected_components, neighbors_count, skeletonize
from .util import (
    acute_angle_between_deg,
    euclidean,
    polyline_length,
    rounded_points,
    roubnd,
    unit_vector,
)

EXTRACTOR_SCHEMA_VERSION = "venation-extractor-1.0"


def _neighbors(
    pixel: tuple[int, int],
    pixels: set[tuple[int, int]],
) -> list[tuple[int, int]]:
    y, x = pixel
    return [
        (y + dy, x + dx)
        for dy, dx in NEIGHBOR_OFFSETS
        if (y + dy, x + dx) in pixels
    ]


def _bfs_path(
    pixels: set[tuple[int, int]],
    start: tuple[int, int],
    goal: tuple[int, int] | None = None,
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    if start not in pixels:
        return [], {}
    distances: dict[tuple[int, int], int] = {start: 0}
    parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    queue: deque[tuple[int, int]] = deque([start])
    while queue:
        current = queue.popleft()
        if goal is not None and current == goal:
            break
        for neighbor in _neighbors(current, pixels):
            if neighbor not in distances:
                distances[neighbor] = distances[current] + 1
                parent[neighbor] = current
                queue.append(neighbor)
    if goal is None:
        return [], distances
    if goal not in distances:
        return [], distances
    path: list[tuple[int, int]] = []
    cursor: tuple[int, int] | None = goal
    while cursor is not None:
        path.append(cursor)
        cursor = parent[cursor]
    path.reverse()
    return path, distances


def _main_tangent(
    main_points: Sequence[Sequence[float]],
    center_index: int,
    window_px: float,
) -> np.ndarray:
    cumulative = [0.0]
    for index in range(1, len(main_points)):
        cumulative.append(cumulative[-1] + euclidean(main_points[index - 1], main_points[index]))
    center_distance = cumulative[center_index]
    low = center_index
    high = center_index
    while low > 0 and center_distance - cumulative[low - 1] <= window_px:
        low -= 1
    while high < len(main_points) - 1 and cumulative[high + 1] - center_distance <= window_px:
        high += 1
    return unit_vector(
        np.asarray(main_points[high], dtype=float)
        - np.asarray(main_points[low], dtype=float)
    )


def _branch_tangent(path: Sequence[Sequence[float]], window_px: float) -> np.ndarray:
    cumulative = [0.0]
    for index in range(1, len(path)):
        cumulative.append(cumulative[-1] + euclidean(path[index - 1], path[index]))
    if len(path) < 2 or cumulative[-1] <= 1e-9:
        return np.array([0.0, 1.0])
    start_index = 0
    for index, distance in enumerate(cumulative):
        if distance >= min(7.0, cumulative[-1] * 0.20):
            start_index = index
            break
    target = min(cumulative[-1], cumulative[start_index] + window_px)
    end_index = len(path) - 1
    for index in range(start_index, len(path)):
        if cumulative[index] >= target:
            end_index = index
            break
    if end_index <= start_index:
        return unit_vector(
            np.asarray(path[-1], dtype=float) - np.asarray(path[0], dtype=float)
        )
    return unit_vector(
        np.asarray(path[end_index], dtype=float)
        - np.asarray(path[start_index], dtype=float)
    )


def _branch_path_and_angle(
    component: set[tuple[int, int]],
    main_points: Sequence[Sequence[float]],
    main_pixels: set[tuple[int, int]],
    main_index_by_pixel: dict[tuple[int, int], int],
    angle_window_px: float,
) -> dict[str, Any] | None:
    touching = [
        pixel
        for pixel in component
        if any(
            (pixel[0] + dy, pixel[1] + dx) in main_pixels
            for dy, dx in NEIGHBOR_OFFSETS
        )
    ]
    if not touching:
        return None

    start = min(
        touching,
        key=lambda pixel: min(
            euclidean([pixel[1], pixel[0]], main_point) for main_point in main_points
        ),
    )
    _, distances = _bfs_path(component, start)
    farthest = max(
        distances,
        key=lambda pixel: (
            distances[pixel],
            euclidean([pixel[1], pixel[0]], [start[1], start[0]]),
        ),
    )
    pixel_path, _ = _bfs_path(component, start, farthest)
    if len(pixel_path) < 2:
        return None

    nearest_main_pixel = min(
        main_pixels,
        key=lambda pixel: euclidean([pixel[1], pixel[0]], [start[1], start[0]]),
    )
    main_index = main_index_by_pixel[nearest_main_pixel]
    junction = [float(nearest_main_pixel[1]), float(nearest_main_pixel[0])]
    path = [junction] + [[float(x), float(y)] for y, x in pixel_path]

    main_tangent = _main_tangent(main_points, main_index, angle_window_px)
    branch_tangent = _branch_tangent(path, angle_window_px)
    branch_angle = acute_angle_between_deg(main_tangent, branch_tangent)
    side = "right" if path[-1][0] >= junction[0] else "left"
    return {
        "junction": junction,
        "main_index": main_index,
        "side": side,
        "branch_angle_deg": branch_angle,
        "path": path,
    }


def _confidence(
    length: float,
    mean_gray: float,
    angle: float,
    config: dict[str, Any],
) -> tuple[float, bool]:
    minimum_length = float(config["minimum_secondary_length_px"])
    minimum_confidence = float(config["minimum_branch_confidence"])
    length_score = float(np.clip((length - minimum_length) / 72.0, 0.0, 1.0))
    contrast_score = float(np.clip((255.0 - mean_gray) / 190.0, 0.0, 1.0))
    angle_score = 1.0 if 15.0 <= angle <= 82.0 else 0.15
    confidence = 0.50 * length_score + 0.30 * contrast_score + 0.20 * angle_score
    pseudo = length < minimum_length or confidence < minimum_confidence
    return float(np.clip(confidence, 0.0, 1.0)), bool(pseudo)


def extract_venation(gray: np.ndarray, config: dict[str, Any]) -> dict[str, Any]:
    skeleton_result = skeletonize(gray, config)
    skeleton = skeleton_result["skeleton"]
    if int(np.count_nonzero(skeleton)) < 10:
        raise RuntimeError("skeleton contains too few pixels")

    degree = neighbors_count(skeleton)
    endpoints = [
        (int(y), int(x)) for y, x in zip(*np.nonzero(skeleton & (degree == 1)))
    ]
    if len(endpoints) < 2:
        raise RuntimeError("skeleton does not contain two free endpoints")
    skeleton_pixels = {
        (int(y), int(x)) for y, x in zip(*np.nonzero(skeleton))
    }
    main_candidate: tuple[float, tuple[int, int], tuple[int, int], list[tuple[int, int]]] | None = None
    for first_index, first in enumerate(endpoints):
        for second in endpoints[first_index + 1 :]:
            candidate_path, _ = _bfs_path(skeleton_pixels, first, second)
            if len(candidate_path) < 2:
                continue
            length = polyline_length(
                [[float(x), float(y)] for y, x in candidate_path]
            )
            vertical_extent = abs(second[0] - first[0])
            verticality = vertical_extent / length if length > 0.0 else 0.0
            score = length * max(0.0, verticality) ** 8
            if main_candidate is None or score > main_candidate[0]:
                main_candidate = (score, first, second, candidate_path)
    if main_candidate is None:
        raise RuntimeError("failed to identify a main-vein endpoint pair")
    _, first, second, main_pixel_path = main_candidate
    if main_pixel_path[0][0] > main_pixel_path[-1][0]:
        main_pixel_path.reverse()
    if len(main_pixel_path) < 2:
        raise RuntimeError("failed to trace the main vein")
    main_pixels = set(main_pixel_path)
    main_index_by_pixel = {
        pixel: index for index, pixel in enumerate(main_pixel_path)
    }
    main_points = [[float(x), float(y)] for y, x in main_pixel_path]
    main_arc = [0.0]
    for index in range(1, len(main_points)):
        main_arc.append(main_arc[-1] + euclidean(main_points[index - 1], main_points[index]))

    remainder = skeleton_pixels - main_pixels
    remainder_image = np.zeros_like(skeleton, dtype=bool)
    if remainder:
        ys, xs = zip(*remainder)
        remainder_image[np.asarray(ys), np.asarray(xs)] = True
    segment_labels, segment_count = connected_components(remainder_image)
    segments: dict[int, set[tuple[int, int]]] = {}
    for segment_id in range(1, segment_count + 1):
        ys, xs = np.nonzero(segment_labels == segment_id)
        segments[segment_id] = {(int(y), int(x)) for y, x in zip(ys, xs)}

    branches: list[dict[str, Any]] = []
    for segment_id, pixels in sorted(segments.items()):
        if not pixels:
            continue
        branch_path = _branch_path_and_angle(
            pixels,
            main_points,
            main_pixels,
            main_index_by_pixel,
            float(config["angle_window_px"]),
        )
        if branch_path is None:
            continue
        path = branch_path["path"]
        length = polyline_length(path)
        artifact_limit = max(
            3.5, float(config["minimum_secondary_length_px"]) * 0.12
        )
        if length < artifact_limit:
            continue
        ys = [min(max(int(round(point[1])), 0), gray.shape[0] - 1) for point in path]
        xs = [min(max(int(round(point[0])), 0), gray.shape[1] - 1) for point in path]
        mean_gray = float(np.mean(gray[np.asarray(ys), np.asarray(xs)]))
        confidence, pseudo = _confidence(
            length, mean_gray, branch_path["branch_angle_deg"], config
        )
        main_index = int(branch_path["main_index"])
        branches.append(
            {
                "branch_id": f"X{len(branches) + 1:03d}",
                "junction": [
                    roubnd(path[0][0]),
                    roubnd(path[0][1]),
                ],
                "start_t": roubnd(
                    main_arc[main_index] / main_arc[-1] if main_arc[-1] > 0.0 else 0.0
                ),
                "side": branch_path["side"],
                "branch_angle_deg": roubnd(branch_path["branch_angle_deg"]),
                "branch_length_px": roubnd(length),
                "branch_confidence": roubnd(confidence),
                "mean_gray": roubnd(mean_gray),
                "is_pseudo_branch": bool(pseudo),
                "used_for_generation": bool(not pseudo),
                "polyline": rounded_points(path),
                "source_segment_id": f"P{segment_id:03d}",
            }
        )

    branches.sort(key=lambda item: (item["start_t"], item["junction"][0], item["branch_id"]))
    for index, branch in enumerate(branches, start=1):
        branch["branch_id"] = f"X{index:03d}"
    accepted = [branch for branch in branches if branch["used_for_generation"]]
    rejected = [branch for branch in branches if not branch["used_for_generation"]]

    return {
        "schema_version": EXTRACTOR_SCHEMA_VERSION,
        "threshold": int(skeleton_result["threshold"]),
        "skeleton_pixels": int(skeleton_result["skeleton_pixels"]),
        "main_vein": {
            "points": rounded_points(main_points),
            "length_px": roubnd(main_arc[-1]),
            "start": rounded_points([main_points[0]])[0],
            "end": rounded_points([main_points[-1]])[0],
        },
        "branches": branches,
        "accepted_branches": accepted,
        "rejected_branches": rejected,
        "generation_conditions": {
            "main_vein_points": rounded_points(main_points),
            "secondary_branches": [
                {
                    "junction": branch["junction"],
                    "start_t": branch["start_t"],
                    "side": branch["side"],
                    "branch_angle_deg": branch["branch_angle_deg"],
                    "polyline": branch["polyline"],
                    "branch_confidence": branch["branch_confidence"],
                }
                for branch in accepted
            ],
        },
        "diagnostics": {
            "threshold": int(skeleton_result["threshold"]),
            "foreground_pixels": int(skeleton_result["foreground_pixels"]),
            "cleaned_pixels": int(skeleton_result["cleaned_pixels"]),
            "skeleton_pixels": int(skeleton_result["skeleton_pixels"]),
            "main_pixels": len(main_pixels),
            "remainder_segments": segment_count,
            "candidate_branches": len(branches),
            "accepted_branches": len(accepted),
            "rejected_branches": len(rejected),
        },
    }
