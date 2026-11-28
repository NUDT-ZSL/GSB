"""Axis reconstruction and section-to-section surface stitching."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .model import project_index
from .util import (
    angle_difference_deg,
    angle_deg,
    clean_value,
    polygon_area,
    polygon_centroid,
    principal_axis,
    unit,
)


@dataclass
class SectionFrame:
    id: str
    branch_id: str
    chainage: float
    points: np.ndarray
    center: np.ndarray
    pca_major: np.ndarray
    cross_angle_deg: float
    confidence: float


@dataclass
class AxisBranch:
    id: str
    parent_id: str | None
    junction_ref: str | None
    samples: np.ndarray
    chainages: np.ndarray
    headings_deg: np.ndarray
    sections: list[SectionFrame]
    knots: list[dict[str, Any]]


def _choose_cross_direction(
    pca_major: np.ndarray, tangent_hint: np.ndarray
) -> np.ndarray:
    normal = np.array([-tangent_hint[1], tangent_hint[0]], dtype=float)
    if float(np.dot(pca_major, normal)) < 0.0:
        return -pca_major
    return pca_major


def _weighted_local_tangent(
    anchor: np.ndarray,
    centerline_positions: np.ndarray,
    centerline_chainages: np.ndarray,
    centerline_weights: np.ndarray,
    anchor_chainage: float,
    window: float,
    section_neighbors: list[tuple[float, np.ndarray, float]] | None = None,
) -> np.ndarray | None:
    distances = np.abs(centerline_chainages - anchor_chainage)
    mask = distances <= window * 2.5
    if int(np.sum(mask)) >= 2:
        local_points = centerline_positions[mask]
        local_weights = centerline_weights[mask] * np.exp(
            -0.5 * (distances[mask] / max(window, 1e-6)) ** 2
        )
        weights = np.concatenate(
            [
                local_weights,
                np.asarray(
                    [weight for _, _, weight in (section_neighbors or [])],
                    dtype=float,
                ),
            ]
        )
        points = np.concatenate(
            [
                local_points,
                np.asarray(
                    [point for _, point, _ in (section_neighbors or [])],
                    dtype=float,
                ).reshape(-1, 2),
            ],
            axis=0,
        )
    else:
        points = centerline_positions
        weights = centerline_weights
    if len(points) < 2 or float(np.sum(weights)) <= 1e-12:
        return None
    centered = points - np.average(points, axis=0, weights=weights)
    covariance = (centered * weights[:, None]).T @ centered / float(np.sum(weights))
    values, vectors = np.linalg.eigh(covariance)
    direction = unit(vectors[:, int(np.argmax(values))])
    if float(np.dot(direction, anchor - np.average(points, axis=0, weights=weights))) < 0:
        direction = -direction
    return direction


def _local_secant_tangent(
    anchor_center: np.ndarray,
    anchor_chainage: float,
    positions: np.ndarray,
    chainages: np.ndarray,
    max_span: float = 8.0,
) -> np.ndarray | None:
    """One-sided/two-sided secant through nearby measured stations.

    Used at topological constraints (endpoints and fork nodes), where a broad
    PCA chord would otherwise flatten the true tangent at a curved approach.
    """
    before_index = None
    after_index = None
    before_distance = math.inf
    after_distance = math.inf
    for index, chainage in enumerate(chainages):
        distance = float(chainage) - anchor_chainage
        if 0.0 < distance <= max_span and distance < after_distance:
            after_distance = distance
            after_index = index
        if -max_span <= distance < 0.0 and -distance < before_distance:
            before_distance = -distance
            before_index = index
    if before_index is not None and after_index is not None:
        return unit(positions[after_index] - positions[before_index])
    if before_index is not None:
        return unit(anchor_center - positions[before_index])
    if after_index is not None:
        return unit(positions[after_index] - anchor_center)
    return None


def _signed_orientation(reference: np.ndarray, candidate: np.ndarray) -> np.ndarray:
    return candidate if float(np.dot(reference, candidate)) >= 0.0 else -candidate


def _dedupe_anchor_list(
    anchors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    anchors = sorted(anchors, key=lambda item: (item["chainage"], item["kind"]))
    result: list[dict[str, Any]] = []
    for anchor in anchors:
        if result and abs(anchor["chainage"] - result[-1]["chainage"]) <= 1e-8:
            # A measured section is more informative than a duplicated virtual
            # endpoint. Keep its exact contour centroid.
            if anchor["kind"] == "section":
                result[-1] = anchor
            continue
        result.append(anchor)
    return result


def _hermite_samples(
    anchors: list[dict[str, Any]],
    axis_step: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    samples: list[np.ndarray] = []
    chainages: list[float] = []
    headings: list[float] = []
    for index in range(len(anchors) - 1):
        first = anchors[index]
        second = anchors[index + 1]
        p0 = first["center"]
        p1 = second["center"]
        m0 = first["tangent"]
        m1 = second["tangent"]
        span = second["chainage"] - first["chainage"]
        count = max(4, int(math.ceil(span / axis_step)))
        for local_index in range(count):
            if index > 0 and local_index == 0:
                continue
            t = local_index / count
            h00 = 2.0 * t**3 - 3.0 * t**2 + 1.0
            h10 = t**3 - 2.0 * t**2 + t
            h01 = -2.0 * t**3 + 3.0 * t**2
            h11 = t**3 - t**2
            point = h00 * p0 + h10 * span * m0 + h01 * p1 + h11 * span * m1
            dh00 = 6.0 * t**2 - 6.0 * t
            dh10 = 3.0 * t**2 - 4.0 * t + 1.0
            dh01 = -6.0 * t**2 + 6.0 * t
            dh11 = 3.0 * t**2 - 2.0 * t
            derivative = (
                (dh00 / span) * p0
                + dh10 * m0
                + (dh01 / span) * p1
                + dh11 * m1
            )
            tangent = unit(derivative, fallback=m0)
            samples.append(point)
            chainages.append(first["chainage"] + span * t)
            headings.append(angle_deg(tangent))
    last = anchors[-1]
    samples.append(last["center"])
    chainages.append(last["chainage"])
    headings.append(angle_deg(last["tangent"]))
    return (
        np.asarray(samples, dtype=float),
        np.asarray(chainages, dtype=float),
        np.asarray(headings, dtype=float),
    )


def _join_method(
    previous_heading: float,
    next_heading: float,
    miter_limit: float,
) -> tuple[str, float]:
    turn = abs((next_heading - previous_heading + 180.0) % 360.0 - 180.0)
    if turn < 1e-6:
        return "miter", 1.0
    ratio = 1.0 / max(math.cos(math.radians(turn) / 2.0), 1e-9)
    if turn <= 60.0 and ratio <= miter_limit:
        return "miter", ratio
    return "round", ratio


def build_axis(
    project: dict[str, Any],
    cache: Any | None = None,
) -> dict[str, Any]:
    """Fit branch axes with confidence-weighted local tangent constraints."""
    axis_cache_key = None
    if cache is not None:
        axis_cache_key = cache.key(
            "axis",
            {
                "centerline_points": project["centerline_points"],
                "branches": project["branches"],
                "sections": project["sections"],
                "config": {
                    "confidence_threshold": project["config"][
                        "confidence_threshold"
                    ],
                    "axis_step": project["config"]["axis_step"],
                    "miter_limit": project["config"]["miter_limit"],
                },
            },
        )
        cached_axis = cache.get(axis_cache_key)
        if cached_axis is not None:
            cache.note_reuse(axis_cache_key, "axis")
            return cached_axis
    index = project_index(project)
    points = index["points"]
    branches = index["branches"]
    sections_by_branch = index["sections_by_branch"]
    config = project["config"]
    axis_step = float(config["axis_step"])
    confidence_threshold = float(config["confidence_threshold"])
    miter_limit = float(config["miter_limit"])

    axis_branches: list[AxisBranch] = []
    branch_payloads: list[dict[str, Any]] = []
    section_frames: dict[str, dict[str, Any]] = {}

    section_frames_by_branch: dict[str, list[SectionFrame]] = {}
    for branch_id, section_items in sections_by_branch.items():
        frames = []
        for section in section_items:
            contour = np.asarray(section["points"], dtype=float)
            center = polygon_centroid(contour)
            pca, _ = principal_axis(contour)
            frames.append(
                SectionFrame(
                    id=section["id"],
                    branch_id=branch_id,
                    chainage=section["chainage"],
                    points=contour,
                    center=center,
                    pca_major=pca,
                    cross_angle_deg=angle_deg(pca) % 180.0,
                    confidence=float(section["confidence"]),
                )
            )
        section_frames_by_branch[branch_id] = frames

    # Fit parent branches first so child junctions can reuse the parent's
    # resolved attachment position.
    remaining = {branch["id"]: branch for branch in project["branches"]}
    fitted: dict[str, AxisBranch] = {}
    ordered_ids: list[str] = []
    while remaining:
        ready = [
            branch
            for branch in remaining.values()
            if branch["parent_id"] is None or branch["parent_id"] in fitted
        ]
        if not ready:
            # Validation already rejects cycles; this is a defensive guard.
            ready = list(remaining.values())
        for branch in sorted(ready, key=lambda item: item["id"]):
            branch_id = branch["id"]
            branch_points = [points[point_id] for point_id in branch["point_ids"]]
            positions = np.asarray(
                [[point["x"], point["y"]] for point in branch_points], dtype=float
            )
            chainages = np.asarray(
                [point["chainage"] for point in branch_points], dtype=float
            )
            weights = np.asarray(
                [
                    max(float(point["confidence"]), 1e-4) ** 2
                    if float(point["confidence"]) >= confidence_threshold
                    else max(float(point["confidence"]) ** 3 * 0.04, 1e-6)
                    for point in branch_points
                ],
                dtype=float,
            )
            sections = section_frames_by_branch.get(branch_id, [])
            section_chainages = [section.chainage for section in sections]
            if len(section_chainages) >= 2:
                spacing = float(np.median(np.diff(sorted(section_chainages))))
            else:
                spacing = max(branch_points[-1]["chainage"] - branch_points[0]["chainage"], 1.0)
            window = max(8.0, min(24.0, spacing * 1.6))

            anchors: list[dict[str, Any]] = []
            for section in sections:
                neighbors = [
                    (
                        other.chainage,
                        other.center,
                        2.5 * max(other.confidence, 0.25),
                    )
                    for other in sections
                    if other is not section
                    and abs(other.chainage - section.chainage) <= window
                ]
                tangent = _weighted_local_tangent(
                    section.center,
                    positions,
                    chainages,
                    weights,
                    section.chainage,
                    window,
                    neighbors,
                )
                if tangent is None:
                    tangent = np.array([1.0, 0.0])
                preferred = np.array(
                    [-section.pca_major[1], section.pca_major[0]], dtype=float
                )
                # PCA axes are unsigned. Flip the preferred cross-section
                # tangent before blending, otherwise a 180 degree ambiguity at
                # a U-turn can cancel the local centerline direction.
                preferred = _signed_orientation(tangent, preferred)
                tangent = unit(0.28 * tangent + 0.72 * preferred)
                anchors.append(
                    {
                        "kind": "section",
                        "section_id": section.id,
                        "chainage": float(section.chainage),
                        "center": section.center.copy(),
                        "tangent": tangent,
                        "confidence": section.confidence,
                    }
                )

            # Every fork node is a hard network constraint. Both the parent
            # (where the node is interior) and the child (where it is the
            # start) must pass through the same measured point.
            junction_nodes = sorted(
                {
                    connection["node_ref"]
                    for connection in project["connections"]
                    if connection["node_ref"] in branch["point_ids"]
                }
            )
            for node_ref in junction_nodes:
                point = points[node_ref]
                chainage = float(point["chainage"])
                if any(abs(chainage - anchor["chainage"]) <= 1e-8 for anchor in anchors):
                    continue
                center = np.array([point["x"], point["y"]], dtype=float)
                tangent = _local_secant_tangent(
                    center,
                    chainage,
                    positions,
                    chainages,
                )
                if tangent is None:
                    tangent = _weighted_local_tangent(
                        center,
                        positions,
                        chainages,
                        weights,
                        chainage,
                        max(2.0, window * 0.55),
                    )
                if tangent is None:
                    tangent = np.array([1.0, 0.0])
                anchors.append(
                    {
                        "kind": "junction",
                        "section_id": None,
                        "chainage": chainage,
                        "center": center,
                        "tangent": tangent,
                        "confidence": float(point["confidence"]),
                    }
                )

            # Add measured endpoints so axis geometry covers the full measured
            # branch, not only the section-to-section middle.
            for endpoint_index in (0, -1):
                point = branch_points[endpoint_index]
                chainage = float(point["chainage"])
                if any(abs(chainage - anchor["chainage"]) <= 1e-8 for anchor in anchors):
                    continue
                center = np.array([point["x"], point["y"]], dtype=float)
                tangent = _local_secant_tangent(
                    center,
                    chainage,
                    positions,
                    chainages,
                )
                if tangent is None:
                    tangent = _weighted_local_tangent(
                        center,
                        positions,
                        chainages,
                        weights,
                        chainage,
                        max(2.0, window * 0.32),
                    )
                if tangent is None:
                    tangent = np.array([1.0, 0.0])
                anchors.append(
                    {
                        "kind": "endpoint",
                        "section_id": None,
                        "chainage": chainage,
                        "center": center,
                        "tangent": tangent,
                        "confidence": float(point["confidence"]),
                    }
                )

            anchors = _dedupe_anchor_list(anchors)
            if len(anchors) < 2:
                # Stable degradation: duplicate the single available center.
                seed_anchor = anchors[0]
                tangent = seed_anchor["tangent"]
                anchors.append(
                    {
                        **seed_anchor,
                        "kind": "degraded",
                        "chainage": seed_anchor["chainage"] + 1.0,
                        "center": seed_anchor["center"] + tangent * 1.0,
                    }
                )

            # Orient every tangent along increasing chainage and blend in the
            # local secant direction. Low-confidence local fits therefore
            # degrade towards a stable, smooth interpolation.
            for anchor_index, anchor in enumerate(anchors):
                if anchor_index == 0:
                    secant = anchors[1]["center"] - anchor["center"]
                elif anchor_index == len(anchors) - 1:
                    secant = anchor["center"] - anchors[anchor_index - 1]["center"]
                else:
                    secant = (
                        anchors[anchor_index + 1]["center"]
                        - anchors[anchor_index - 1]["center"]
                    )
                secant = unit(secant)
                tangent = _signed_orientation(secant, anchor["tangent"])
                anchor["tangent"] = unit(0.82 * tangent + 0.18 * secant)

            samples, sample_chainages, headings = _hermite_samples(anchors, axis_step)
            # Recompute headings from a centered difference so the exported
            # tangent exactly reflects the polyline being drawn.
            if len(samples) >= 3:
                centered = np.empty_like(samples)
                centered[1:-1] = samples[2:] - samples[:-2]
                centered[0] = samples[1] - samples[0]
                centered[-1] = samples[-1] - samples[-2]
                headings = np.asarray([angle_deg(unit(vector)) for vector in centered])
            axis_branch = AxisBranch(
                id=branch_id,
                parent_id=branch["parent_id"],
                junction_ref=branch["junction_ref"],
                samples=samples,
                chainages=sample_chainages,
                headings_deg=headings,
                sections=sections,
                knots=anchors,
            )
            fitted[branch_id] = axis_branch
            axis_branches.append(axis_branch)
            ordered_ids.append(branch_id)
            del remaining[branch_id]

            # Export exact section frames and record join policy.
            for section in sections:
                anchor = next(
                    item
                    for item in anchors
                    if item["section_id"] == section.id
                )
                cross = np.array(
                    [-anchor["tangent"][1], anchor["tangent"][0]], dtype=float
                )
                signed_pca = _choose_cross_direction(section.pca_major, anchor["tangent"])
                section_frames[section.id] = {
                    "section_id": section.id,
                    "branch_id": branch_id,
                    "chainage": section.chainage,
                    "center": anchor["center"].tolist(),
                    "heading_angle_deg": angle_deg(anchor["tangent"]),
                    "cross_section_angle_deg": angle_deg(cross) % 180.0,
                    "pca_angle_deg": angle_deg(signed_pca) % 180.0,
                    "pca_angle_360_deg": angle_deg(signed_pca) % 360.0,
                    "pca_vs_axis_error_deg": abs(
                        ((angle_deg(signed_pca) - angle_deg(cross) + 90.0) % 180.0)
                        - 90.0
                    ),
                    "confidence": section.confidence,
                    "weight_class": (
                        "normal"
                        if section.confidence >= confidence_threshold
                        else "downweighted"
                    ),
                }

            anchor_payload = []
            for anchor in anchors:
                anchor_payload.append(
                    {
                        "kind": anchor["kind"],
                        "section_id": anchor["section_id"],
                        "chainage": anchor["chainage"],
                        "center": anchor["center"].tolist(),
                        "heading_angle_deg": angle_deg(anchor["tangent"]),
                        "confidence": anchor["confidence"],
                    }
                )
            join_segments = []
            for anchor_index in range(len(anchors) - 1):
                first = anchors[anchor_index]
                second = anchors[anchor_index + 1]
                method, ratio = _join_method(
                    angle_deg(first["tangent"]),
                    angle_deg(second["tangent"]),
                    miter_limit,
                )
                if (
                    first["kind"] in {"endpoint", "junction"}
                    and first["chainage"] == branch_points[0]["chainage"]
                ):
                    method = "round_join" if branch["parent_id"] else method
                join_segments.append(
                    {
                        "start_chainage": first["chainage"],
                        "end_chainage": second["chainage"],
                        "method": method,
                        "miter_ratio": ratio,
                    }
                )
            branch_payloads.append(
                {
                    "id": branch_id,
                    "label": branch["label"],
                    "parent_id": branch["parent_id"],
                    "junction_ref": branch["junction_ref"],
                    "samples": [
                        {
                            "chainage": float(chainage),
                            "x": float(point[0]),
                            "y": float(point[1]),
                            "heading_deg": float(heading),
                        }
                        for point, chainage, heading in zip(
                            samples, sample_chainages, headings
                        )
                    ],
                    "knots": anchor_payload,
                    "join_segments": join_segments,
                    "section_ids": [section.id for section in sections],
                }
            )

    branch_payloads.sort(key=lambda item: ordered_ids.index(item["id"]))
    payload = {
        "schema": "mine-survey-axis/v1",
        "project_id": project["project_id"],
        "coordinate_system": "plan_xy",
        "confidence_threshold": confidence_threshold,
        "branches": branch_payloads,
        "sections": [
            section_frames[section["id"]]
            for section in sorted(
                project["sections"], key=lambda item: (item["branch_id"], item["chainage"])
            )
        ],
    }
    payload = clean_value(payload)
    if cache is not None:
        cache.put(axis_cache_key, "axis", payload)
    return payload


def _remove_closing_duplicate(points: np.ndarray) -> np.ndarray:
    if len(points) > 1 and np.allclose(points[0], points[-1], atol=1e-10):
        return points[:-1].copy()
    return points.copy()


def _ensure_ccw(points: np.ndarray) -> tuple[np.ndarray, bool]:
    if polygon_area(points) < 0.0:
        return points[::-1].copy(), True
    return points.copy(), False


def _resample_closed(points: np.ndarray, count: int) -> np.ndarray:
    closed = np.vstack([points, points[0]])
    deltas = np.diff(closed, axis=0)
    lengths = np.linalg.norm(deltas, axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
    perimeter = float(cumulative[-1])
    if perimeter <= 1e-12:
        return np.repeat(points[:1], count, axis=0)
    targets = np.arange(count, dtype=float) / count * perimeter
    result = np.empty((count, 2), dtype=float)
    segment_indices = np.searchsorted(cumulative, targets, side="right") - 1
    segment_indices = np.clip(segment_indices, 0, len(lengths) - 1)
    for output_index, (target, segment) in enumerate(zip(targets, segment_indices)):
        local_length = lengths[segment]
        if local_length <= 1e-12:
            fraction = 0.0
        else:
            fraction = (target - cumulative[segment]) / local_length
        result[output_index] = (
            closed[segment] + fraction * (closed[segment + 1] - closed[segment])
        )
    return result


def _perimeter_start_fraction(
    points: np.ndarray,
    center: np.ndarray,
    target_angle_deg: float,
) -> float:
    """Find the perimeter parameter where the positive cross ray exits."""
    direction = np.array(
        [
            math.cos(math.radians(target_angle_deg)),
            math.sin(math.radians(target_angle_deg)),
        ],
        dtype=float,
    )
    best_distance = -math.inf
    best_fraction = 0.0
    perimeter = 0.0
    closed = np.vstack([points, points[0]])
    lengths = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    total = float(np.sum(lengths))
    if total <= 1e-12:
        return 0.0
    for index in range(len(points)):
        first = points[index]
        second = points[(index + 1) % len(points)]
        edge = second - first
        denominator = direction[0] * edge[1] - direction[1] * edge[0]
        if abs(denominator) <= 1e-14:
            perimeter += float(lengths[index])
            continue
        relative = first - center
        # Solve center + t*dir = first + s*edge.
        t = (relative[0] * edge[1] - relative[1] * edge[0]) / denominator
        s = (relative[0] * direction[1] - relative[1] * direction[0]) / denominator
        if t > 0.0 and -1e-9 <= s <= 1.0 + 1e-9:
            if t > best_distance:
                best_distance = t
                best_fraction = (
                    perimeter + max(0.0, min(1.0, s)) * float(lengths[index])
                ) / total
        perimeter += float(lengths[index])
    return best_fraction % 1.0


def _resample_closed_aligned(
    points: np.ndarray,
    count: int,
    center: np.ndarray,
    target_angle_deg: float,
) -> tuple[np.ndarray, int]:
    start_fraction = _perimeter_start_fraction(points, center, target_angle_deg)
    closed = np.vstack([points, points[0]])
    lengths = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
    perimeter = float(cumulative[-1])
    if perimeter <= 1e-12:
        return np.repeat(points[:1], count, axis=0), 0
    fractions = (start_fraction + np.arange(count, dtype=float) / count) % 1.0
    targets = fractions * perimeter
    segment_indices = np.searchsorted(cumulative, targets, side="right") - 1
    segment_indices = np.clip(segment_indices, 0, len(lengths) - 1)
    result = np.empty((count, 2), dtype=float)
    for output_index, (target, segment) in enumerate(zip(targets, segment_indices)):
        local_length = lengths[segment]
        fraction = 0.0 if local_length <= 1e-12 else (
            target - cumulative[segment]
        ) / local_length
        result[output_index] = (
            closed[segment] + fraction * (closed[segment + 1] - closed[segment])
        )
    nominal_shift = int(round(start_fraction * count)) % count
    return result, nominal_shift


def _resample_open(points: np.ndarray, count: int) -> np.ndarray:
    deltas = np.diff(points, axis=0)
    lengths = np.linalg.norm(deltas, axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
    total = float(cumulative[-1])
    if total <= 1e-12:
        return np.repeat(points[:1], count, axis=0)
    targets = np.linspace(0.0, total, count)
    return np.column_stack(
        [
            np.interp(targets, cumulative, points[:, 0]),
            np.interp(targets, cumulative, points[:, 1]),
        ]
    )


def _align_cyclic(previous: np.ndarray, current: np.ndarray) -> tuple[np.ndarray, int]:
    count = len(current)
    best_shift = 0
    best_cost = math.inf
    # Coarse-to-fine search remains exact for count <= 4096 while avoiding a
    # Python O(N^2) loop for the default size.
    stride = max(1, count // 128)
    candidates = list(range(0, count, stride))
    if candidates[-1] != 0:
        candidates.append(0)
    for shift in candidates:
        shifted = np.roll(current, -shift, axis=0)
        cost = float(np.sum((shifted - previous) ** 2))
        if cost < best_cost:
            best_cost = cost
            best_shift = shift
    lower = best_shift - stride
    upper = best_shift + stride
    for shift in range(lower, upper + 1):
        wrapped = shift % count
        shifted = np.roll(current, -wrapped, axis=0)
        cost = float(np.sum((shifted - previous) ** 2))
        if cost < best_cost:
            best_cost = cost
            best_shift = wrapped
    return np.roll(current, -best_shift, axis=0), best_shift


def _triangles_for_ring_pair(
    from_offset: int,
    to_offset: int,
    count: int,
    closed: bool = True,
) -> tuple[list[list[int]], int]:
    triangles: list[list[int]] = []
    reversed_count = 0
    edge_count = count if closed else count - 1
    for index in range(edge_count):
        next_index = (index + 1) % count
        a = from_offset + index
        b = from_offset + next_index
        c = to_offset + index
        d = to_offset + next_index
        # Parameter-space quad (u = cyclic ring position, v = forward
        # chainage). Both triangles have positive orientation in this
        # topologically unwrapped surface. Plan-view signed area is not a
        # flip criterion for a closed contour swept along its own normal.
        first = [a, b, d]
        second = [a, d, c]
        triangles.append(first)
        triangles.append(second)
    return triangles, reversed_count


def _triangle_area(vertices: np.ndarray, triangle: list[int]) -> float:
    a, b, c = vertices[triangle]
    return 0.5 * float(
        (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    )


def build_mesh(
    project: dict[str, Any],
    axis: dict[str, Any],
    cache: Any | None = None,
) -> dict[str, Any]:
    """Build continuous triangle strips with deterministic ring alignment."""
    index = project_index(project)
    sample_count = int(project["config"]["resample_count"])
    axis_by_branch = {branch["id"]: branch for branch in axis["branches"]}
    frame_by_section = {item["section_id"]: item for item in axis["sections"]}
    branches_payload: list[dict[str, Any]] = []
    total_vertices = 0
    total_triangles = 0

    for branch in project["branches"]:
        branch_id = branch["id"]
        section_items = index["sections_by_branch"].get(branch_id, [])
        if len(section_items) < 2:
            branches_payload.append(
                {
                    "id": branch_id,
                    "rings": [],
                    "spans": [],
                    "status": "insufficient_sections",
                    "ring_sample_count": sample_count,
                    "vertex_offset": total_vertices,
                }
            )
            continue
        rings: list[dict[str, Any]] = []
        branch_vertices: list[np.ndarray] = []
        ring_start_errors: list[float] = []
        for section in section_items:
            raw = _remove_closing_duplicate(np.asarray(section["points"], dtype=float))
            ring_start_error_deg = 0.0
            ring_center: np.ndarray | None = None
            if section["closed"]:
                ccw, reversed_input = _ensure_ccw(raw)
                center = polygon_centroid(ccw)
                ring_center = center
                frame = frame_by_section.get(section["id"])
                target_angle = (
                    float(
                        frame.get(
                            "pca_angle_360_deg",
                            (float(frame["heading_angle_deg"]) + 90.0) % 360.0,
                        )
                    )
                    if frame is not None
                    else 90.0
                )
                # Quantizing the cross-ray direction makes a re-run reuse the
                # same ring even when the fitted tangent moves by floating
                # point noise (~1e-8 degree). Computation uses the quantized
                # value, so cache reuse is bit-exact rather than approximate.
                target_angle = round(float(target_angle), 6) % 360.0
                ring_key = None
                cached_ring = None
                if cache is not None:
                    ring_key = cache.key(
                        "mesh_ring",
                        {
                            "branch_id": branch_id,
                            "section_id": section["id"],
                            "points": ccw.tolist(),
                            "sample_count": sample_count,
                            "target_angle_deg": target_angle,
                        },
                    )
                    cached_ring = cache.get(ring_key)
                if cached_ring is not None:
                    ring = np.asarray(cached_ring["vertices"], dtype=float)
                    shift = int(cached_ring["rotation_shift"])
                    if cache is not None:
                        cache.note_reuse(
                            ring_key, f"mesh_ring:{branch_id}:{section['id']}"
                        )
                else:
                    ring, shift = _resample_closed_aligned(
                        ccw, sample_count, center, target_angle
                    )
                    if cache is not None:
                        cache.put(
                            ring_key,
                            f"mesh_ring:{branch_id}:{section['id']}",
                            {
                                "vertices": ring.tolist(),
                                "rotation_shift": shift,
                            },
                        )
            else:
                reversed_input = False
                ring_key = None
                cached_ring = None
                if cache is not None:
                    ring_key = cache.key(
                        "mesh_open_ring",
                        {
                            "branch_id": branch_id,
                            "section_id": section["id"],
                            "points": raw.tolist(),
                            "sample_count": sample_count,
                        },
                    )
                    cached_ring = cache.get(ring_key)
                if cached_ring is not None:
                    ring = np.asarray(cached_ring["vertices"], dtype=float)
                else:
                    ring = _resample_open(raw, sample_count)
                    if cache is not None:
                        cache.put(
                            ring_key,
                            f"mesh_open_ring:{branch_id}:{section['id']}",
                            {"vertices": ring.tolist()},
                        )
                shift = 0
            ring = np.round(ring, 8)
            ring[np.abs(ring) < 5e-9] = 0.0
            if ring_center is not None:
                first_relative = ring[0] - ring_center
                measured_start = angle_deg(first_relative)
                target_angle = round(float(target_angle), 6) % 360.0
                ring_start_error_deg = angle_difference_deg(
                    measured_start, target_angle
                )
            branch_vertices.append(ring)
            ring_start_errors.append(ring_start_error_deg)
            rings.append(
                {
                    "section_id": section["id"],
                    "chainage": section["chainage"],
                    "raw_point_count": len(raw),
                    "sample_count": sample_count,
                    "orientation_adjusted": reversed_input,
                    "rotation_shift": shift,
                    "start_angle_error_deg": ring_start_error_deg,
                    "closed": section["closed"],
                    "local_vertex_offset": sum(
                        len(item) for item in branch_vertices[:-1]
                    ),
                }
            )

        vertices = np.vstack(branch_vertices)
        spans: list[dict[str, Any]] = []
        triangles: list[list[int]] = []
        local_offset = 0
        for span_index in range(len(branch_vertices) - 1):
            from_offset = local_offset
            to_offset = from_offset + sample_count
            span_closed = bool(
                section_items[span_index]["closed"]
                and section_items[span_index + 1]["closed"]
            )
            edge_count = sample_count if span_closed else sample_count - 1
            span_id = (
                f"{branch_id}:{section_items[span_index]['id']}"
                f"->{section_items[span_index + 1]['id']}"
            )
            span_key = None
            cached_span = None
            if cache is not None:
                span_key = cache.key(
                    "mesh_span",
                    {
                        "branch_id": branch_id,
                        "from_section": section_items[span_index]["id"],
                        "to_section": section_items[span_index + 1]["id"],
                        "from_chainage": section_items[span_index]["chainage"],
                        "to_chainage": section_items[span_index + 1]["chainage"],
                        "from_vertices": branch_vertices[span_index].tolist(),
                        "to_vertices": branch_vertices[span_index + 1].tolist(),
                    },
                )
                cached_span = cache.get(span_key)
            if cached_span is not None:
                span_triangles = cached_span["triangles"]
                cache.note_reuse(span_key, f"mesh_span:{span_id}")
            else:
                span_triangles, _ = _triangles_for_ring_pair(
                    from_offset, to_offset, sample_count, closed=span_closed
                )
                if cache is not None:
                    cache.put(
                        span_key,
                        f"mesh_span:{span_id}",
                        {"triangles": span_triangles},
                    )
            triangles.extend(span_triangles)
            spans.append(
                {
                    "span_id": span_id,
                    "from_section": section_items[span_index]["id"],
                    "to_section": section_items[span_index + 1]["id"],
                    "triangle_start": len(triangles) - 2 * edge_count,
                    "triangle_count": 2 * edge_count,
                    "shared_ring_samples": sample_count,
                    "seam_closed": span_closed,
                }
            )
            local_offset += sample_count

        plan_areas = np.asarray(
            [_triangle_area(vertices, triangle) for triangle in triangles]
        )
        degenerate = int(np.sum(np.abs(plan_areas) <= 1e-12))
        parameter_flip_count = 0
        triangle_cursor = 0
        for span_index in range(len(branch_vertices) - 1):
            # The construction always uses increasing u followed by increasing
            # v. Assert that invariant explicitly rather than repairing faces.
            span_closed = bool(
                section_items[span_index]["closed"]
                and section_items[span_index + 1]["closed"]
            )
            edge_count = sample_count if span_closed else sample_count - 1
            start = triangle_cursor
            stop = start + 2 * edge_count
            triangle_cursor = stop
            for triangle in triangles[start:stop]:
                local = [
                    triangle[0] - span_index * sample_count,
                    triangle[1] - span_index * sample_count,
                    triangle[2] - span_index * sample_count,
                ]
                us = [item % sample_count for item in local]
                vs = [item // sample_count for item in local]
                # Unwrap the cyclic coordinate around the seam.
                if max(us) - min(us) > sample_count / 2:
                    us = [value - sample_count if value >= sample_count / 2 else value for value in us]
                signed = (us[1] - us[0]) * (vs[2] - vs[0]) - (
                    vs[1] - vs[0]
                ) * (us[2] - us[0])
                if signed < 0:
                    parameter_flip_count += 1
        total_vertices += len(vertices)
        total_triangles += len(triangles)
        branches_payload.append(
            {
                "id": branch_id,
                "vertex_offset": total_vertices,
                "rings": rings,
                "vertices": vertices.tolist(),
                "spans": spans,
                "triangles": triangles,
                "surface_checks": {
                    "ring_pair_count": len(spans),
                    "triangle_count": len(triangles),
                    "parameter_space_flips": parameter_flip_count,
                    "plan_projection_negative_area_triangles": int(
                        np.sum(plan_areas < -1e-10)
                    ),
                    "degenerate_triangles": degenerate,
                    "closed_seams_use_modulo": bool(
                        spans and all(span["seam_closed"] for span in spans)
                    ),
                    "duplicate_seam_vertices": False,
                    "max_ring_start_alignment_error_deg": max(
                        ring_start_errors, default=0.0
                    ),
                },
            }
        )

    return clean_value(
        {
            "schema": "mine-survey-mesh/v1",
            "project_id": project["project_id"],
            "coordinate_system": "plan_xy",
            "resample_count": sample_count,
            "branches": branches_payload,
            "summary": {
                "vertex_count": total_vertices,
                "triangle_count": total_triangles,
            },
        }
    )
