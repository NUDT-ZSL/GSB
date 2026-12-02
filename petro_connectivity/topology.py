from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .masks import (
    label_components,
    path_length,
    shortest_path,
)


@dataclass
class TopologyContext:
    skeleton: np.ndarray
    labels: np.ndarray
    components: list[Any]
    diagnostics: dict[str, Any]
    component_structures: dict[str, dict[str, Any]]
    endpoints: list[dict[str, Any]]
    endpoint_ownership: list[dict[str, Any]]


def _distance_to_polyline_xy(
    point_xy: tuple[float, float], polyline_xy: list[tuple[float, float]]
) -> float:
    best = float("inf")
    px, py = point_xy
    for ax, ay, bx, by in (
        (
            polyline_xy[index][0],
            polyline_xy[index][1],
            polyline_xy[index + 1][0],
            polyline_xy[index + 1][1],
        )
        for index in range(len(polyline_xy) - 1)
    ):
        vx, vy = bx - ax, by - ay
        denominator = vx * vx + vy * vy
        if denominator == 0:
            distance = math.hypot(px - ax, py - ay)
        else:
            t = max(
                0.0,
                min(1.0, ((px - ax) * vx + (py - ay) * vy) / denominator),
            )
            qx, qy = ax + t * vx, ay + t * vy
            distance = math.hypot(px - qx, py - qy)
        if distance < best:
            best = distance
    if len(polyline_xy) == 1:
        best = math.hypot(px - polyline_xy[0][0], py - polyline_xy[0][1])
    return best


def _component_id(labels: np.ndarray, y: int, x: int) -> str:
    return f"SK{int(labels[y, x])}"


def associate_structures(
    skeleton: np.ndarray,
    connections: dict[str, Any],
    diagnostics: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    labels, components = label_components(skeleton, connectivity=8)
    component_structures: dict[str, dict[str, Any]] = {}
    pixel_associations: dict[str, dict[str, list[tuple[int, int, float]]]] = {}
    for component in components:
        component_id = f"SK{component.label}"
        pixel_associations[component_id] = {
            "pores": [],
            "throats": [],
        }

    pore_thresholds = {
        pore["pore_id"]: float(pore["radius_px"]) + 3.0
        for pore in connections["pores"]
    }
    throat_thresholds = {
        throat["throat_id"]: float(throat["width_px"]) / 2.0 + 1.75
        for throat in connections["throats"]
    }
    throat_polylines = {
        throat["throat_id"]: [
            (float(x), float(y)) for x, y in throat["centerline_px"]
        ]
        for throat in connections["throats"]
    }
    pore_centers = {
        pore["pore_id"]: (float(pore["center_px"][0]), float(pore["center_px"][1]))
        for pore in connections["pores"]
    }

    for component in components:
        component_id = f"SK{component.label}"
        throat_counts: dict[str, int] = {}
        throat_min_distances: dict[str, float] = {}
        pore_counts: dict[str, int] = {}
        pore_min_distances: dict[str, float] = {}
        for y, x in component.pixels:
            px, py = float(x), float(y)
            for throat_id, polyline in throat_polylines.items():
                distance = _distance_to_polyline_xy((px, py), polyline)
                if distance <= throat_thresholds[throat_id]:
                    throat_counts[throat_id] = throat_counts.get(throat_id, 0) + 1
                    throat_min_distances[throat_id] = min(
                        throat_min_distances.get(throat_id, float("inf")), distance
                    )
                    pixel_associations[component_id]["throats"].append(
                        (y, x, distance)
                    )
            for pore_id, center in pore_centers.items():
                distance = math.hypot(px - center[0], py - center[1])
                if distance <= pore_thresholds[pore_id]:
                    pore_counts[pore_id] = pore_counts.get(pore_id, 0) + 1
                    pore_min_distances[pore_id] = min(
                        pore_min_distances.get(pore_id, float("inf")), distance
                    )
                    pixel_associations[component_id]["pores"].append((y, x, distance))

        throat_details = []
        truth_components = set()
        for throat in connections["throats"]:
            throat_id = throat["throat_id"]
            if throat_id not in throat_counts:
                continue
            truth_component_id = next(
                route["truth_component"]
                for route in connections["routes"]
                if route["throat_id"] == throat_id
            )
            truth_components.add(truth_component_id)
            throat_details.append(
                {
                    "throat_id": throat_id,
                    "truth_component_id": truth_component_id,
                    "overlap_pixels": throat_counts[throat_id],
                    "min_distance_px": round(
                        throat_min_distances[throat_id], 3
                    ),
                    "end_pores": list(throat["end_pores"]),
                }
            )

        pore_details = [
            {
                "pore_id": pore_id,
                "overlap_pixels": pore_counts[pore_id],
                "min_distance_px": round(pore_min_distances[pore_id], 3),
            }
            for pore in connections["pores"]
            if (pore_id := pore["pore_id"]) in pore_counts
        ]
        component_structures[component_id] = {
            "component_id": component_id,
            "pixel_count": component.size,
            "pores": pore_details,
            "throats": throat_details,
            "truth_component_ids": sorted(truth_components),
        }
    return component_structures, pixel_associations


def map_endpoints(
    skeleton: np.ndarray,
    connections: dict[str, Any],
    component_structures: dict[str, dict[str, Any]],
    diagnostics: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    labels, _ = label_components(skeleton, connectivity=8)
    throat_polylines = {
        throat["throat_id"]: [
            (float(x), float(y)) for x, y in throat["centerline_px"]
        ]
        for throat in connections["throats"]
    }
    throat_widths = {
        throat["throat_id"]: float(throat["width_px"])
        for throat in connections["throats"]
    }
    end_pores = {
        throat["throat_id"]: list(throat["end_pores"])
        for throat in connections["throats"]
    }
    endpoint_maps: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    for index, endpoint in enumerate(diagnostics["endpoints"], start=1):
        y, x = int(endpoint["y"]), int(endpoint["x"])
        component_id = _component_id(labels, y, x)
        nearest_pore = None
        nearest_pore_distance = float("inf")
        for pore in connections["pores"]:
            cx, cy = float(pore["center_px"][0]), float(pore["center_px"][1])
            distance = math.hypot(x - cx, y - cy)
            if distance <= float(pore["radius_px"]) + 3.0 and distance < nearest_pore_distance:
                nearest_pore = pore["pore_id"]
                nearest_pore_distance = distance

        nearest_throat = None
        nearest_throat_distance = float("inf")
        for throat_id, polyline in throat_polylines.items():
            distance = _distance_to_polyline_xy((float(x), float(y)), polyline)
            if (
                distance <= throat_widths[throat_id] / 2.0 + 5.0
                and distance < nearest_throat_distance
            ):
                nearest_throat = throat_id
                nearest_throat_distance = distance

        component_throats = [
            item["throat_id"]
            for item in component_structures[component_id]["throats"]
        ]
        allowed_pores = sorted(
            {
                pore_id
                for throat_id in component_throats
                for pore_id in end_pores[throat_id]
            }
        )
        mapped_throat = nearest_throat
        if mapped_throat is None and component_throats:
            mapped_throat = min(
                component_throats,
                key=lambda throat_id: _distance_to_polyline_xy(
                    (float(x), float(y)), throat_polylines[throat_id]
                ),
            )

        owner_status = "matched"
        mismatch_reason = None
        if nearest_pore is not None:
            if allowed_pores and nearest_pore not in allowed_pores:
                owner_status = "mismatch"
                mismatch_reason = "pore_not_declared_for_component_throat"
        elif mapped_throat is not None:
            owner_status = "mismatch"
            mismatch_reason = "endpoint_not_at_declared_pore"
        else:
            owner_status = "unmapped"
            mismatch_reason = "endpoint_has_no_nearby_pore_or_throat"

        mapping = {
            "endpoint_id": f"EP{index}",
            "component_id": component_id,
            "position_xy": [x, y],
            "assigned_pore": nearest_pore,
            "assigned_throat": mapped_throat,
            "owner_status": owner_status,
            "allowed_pores": allowed_pores,
            "reason": mismatch_reason,
        }
        endpoint_maps.append(mapping)
        if owner_status != "matched":
            mismatches.append(
                {
                    "item_id": f"TD-OWNERSHIP-{index:02d}",
                    "kind": "endpoint_ownership_mismatch",
                    "endpoint_id": mapping["endpoint_id"],
                    "component_id": component_id,
                    "position_xy": [x, y],
                    "assigned_pore": nearest_pore,
                    "assigned_throat": mapped_throat,
                    "declared_end_pores": end_pores.get(mapped_throat, []),
                    "reason": mismatch_reason,
                }
            )
    return endpoint_maps, mismatches


def _closest_pore_pixel(
    skeleton: np.ndarray,
    labels: np.ndarray,
    component_id: str,
    pore: dict[str, Any],
) -> tuple[int, int] | None:
    target_label = int(component_id[2:])
    cx, cy = float(pore["center_px"][0]), float(pore["center_px"][1])
    ys, xs = np.where(labels == target_label)
    candidates = [
        (int(y), int(x))
        for y, x in zip(ys, xs)
        if math.hypot(x - cx, y - cy) <= float(pore["radius_px"]) + 3.0
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda point: math.hypot(point[1] - cx, point[0] - cy))


def route_connectivity(
    skeleton: np.ndarray,
    labels: np.ndarray,
    connections: dict[str, Any],
    component_structures: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    pore_by_id = {pore["pore_id"]: pore for pore in connections["pores"]}
    results: list[dict[str, Any]] = []
    for route in connections["routes"]:
        throat_id = route["throat_id"]
        candidate_components = [
            component_id
            for component_id, structure in component_structures.items()
            if throat_id in [item["throat_id"] for item in structure["throats"]]
        ]
        connected_component = None
        path = None
        for component_id in candidate_components:
            structure = component_structures[component_id]
            component_pores = {item["pore_id"] for item in structure["pores"]}
            if route["pore_a"] not in component_pores or route["pore_b"] not in component_pores:
                continue
            start = _closest_pore_pixel(
                skeleton, labels, component_id, pore_by_id[route["pore_a"]]
            )
            goal = _closest_pore_pixel(
                skeleton, labels, component_id, pore_by_id[route["pore_b"]]
            )
            if start is None or goal is None:
                continue
            candidate_path = shortest_path(skeleton, start, goal)
            if candidate_path is None:
                continue
            connected_component = component_id
            path = candidate_path
            break
        results.append(
            {
                "route_id": route["route_id"],
                "throat_id": throat_id,
                "pore_a": route["pore_a"],
                "pore_b": route["pore_b"],
                "truth_component_id": route["truth_component"],
                "connected_component_id": connected_component,
                "existence_connected": connected_component is not None,
                "skeleton_path_length_px": (
                    round(path_length(path), 2) if path is not None else None
                ),
                "skeleton_path_pixel_count": len(path) if path is not None else 0,
                "path_start_xy": (
                    [path[0][1], path[0][0]] if path is not None else None
                ),
                "path_end_xy": (
                    [path[-1][1], path[-1][0]] if path is not None else None
                ),
                "associated_component_ids": candidate_components,
            }
        )
    return results


def _midpoint_of_path(path: list[tuple[int, int]]) -> tuple[float, float]:
    if not path:
        raise ValueError("empty path")
    total = path_length(path)
    target = total / 2.0
    accumulated = 0.0
    for (y0, x0), (y1, x1) in zip(path, path[1:]):
        step = math.hypot(x1 - x0, y1 - y0)
        if accumulated + step >= target:
            ratio = 0.0 if step == 0 else (target - accumulated) / step
            return (x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio)
        accumulated += step
    return float(path[-1][1]), float(path[-1][0])


def _nearest_path_between_pixels(
    skeleton: np.ndarray,
    labels: np.ndarray,
    component_id: str,
    polyline_a: list[tuple[float, float]],
    polyline_b: list[tuple[float, float]],
    threshold: float,
) -> tuple[list[tuple[int, int]] | None, tuple[int, int] | None, tuple[int, int] | None]:
    target_label = int(component_id[2:])
    ys, xs = np.where(labels == target_label)
    points_a = [
        (int(y), int(x))
        for y, x in zip(ys, xs)
        if _distance_to_polyline_xy((float(x), float(y)), polyline_a) <= threshold
    ]
    points_b = [
        (int(y), int(x))
        for y, x in zip(ys, xs)
        if _distance_to_polyline_xy((float(x), float(y)), polyline_b) <= threshold
    ]
    if not points_a or not points_b:
        return None, None, None
    best_pair = None
    best_distance = float("inf")
    for point_a in points_a:
        for point_b in points_b:
            distance = math.hypot(point_a[1] - point_b[1], point_a[0] - point_b[0])
            if distance < best_distance and point_a != point_b:
                best_pair = (point_a, point_b)
                best_distance = distance
    if best_pair is None:
        return None, None, None
    point_a, point_b = best_pair
    path = shortest_path(skeleton, point_a, point_b)
    return path, point_a, point_b


def _raw_corridor_evidence(
    raw_mask: np.ndarray,
    point_a_xy: tuple[float, float],
    point_b_xy: tuple[float, float],
    half_width: int = 3,
) -> dict[str, Any]:
    height, width = raw_mask.shape
    length = math.hypot(
        point_b_xy[0] - point_a_xy[0], point_b_xy[1] - point_a_xy[1]
    )
    if length == 0:
        return {
            "corridor_half_width_px": half_width,
            "corridor_samples": 0,
            "raw_foreground_pixels": 0,
            "raw_foreground_fraction": 0.0,
        }
    normal_x = -(point_b_xy[1] - point_a_xy[1]) / length
    normal_y = (point_b_xy[0] - point_a_xy[0]) / length
    samples = max(2, int(math.ceil(length * 2.0)))
    raw_positive = 0
    raw_samples = 0
    for index in range(samples + 1):
        t = index / samples
        x = point_a_xy[0] + (point_b_xy[0] - point_a_xy[0]) * t
        y = point_a_xy[1] + (point_b_xy[1] - point_a_xy[1]) * t
        for offset in range(-half_width, half_width + 1):
            xx = int(round(x + normal_x * offset))
            yy = int(round(y + normal_y * offset))
            if 0 <= yy < height and 0 <= xx < width:
                raw_samples += 1
                if raw_mask[yy, xx]:
                    raw_positive += 1
    return {
        "corridor_half_width_px": half_width,
        "corridor_samples": raw_samples,
        "raw_foreground_pixels": raw_positive,
        "raw_foreground_fraction": round(
            raw_positive / max(1, raw_samples), 4
        ),
    }


def _nearest_gap(
    connections: dict[str, Any], throat_id: str, point_xy: tuple[float, float]
) -> tuple[dict[str, Any] | None, float | None]:
    gaps = [
        gap
        for gap in connections.get("injection_gaps", [])
        if gap["throat_id"] == throat_id
    ]
    if not gaps:
        return None, None
    gap = min(
        gaps,
        key=lambda item: math.hypot(
            point_xy[0] - float(item["center"][0]),
            point_xy[1] - float(item["center"][1]),
        ),
    )
    distance = math.hypot(
        point_xy[0] - float(gap["center"][0]),
        point_xy[1] - float(gap["center"][1]),
    )
    return gap, distance


def detect_breaks(
    skeleton: np.ndarray,
    labels: np.ndarray,
    connections: dict[str, Any],
    diagnostics: dict[str, Any],
    route_results: list[dict[str, Any]],
    raw_mask: np.ndarray,
    signal_truth: np.ndarray,
    noise_mask: np.ndarray,
    gap_cut_mask: np.ndarray,
    se_scale: int,
) -> list[dict[str, Any]]:
    endpoint_items = diagnostics["endpoints"]
    breaks: list[dict[str, Any]] = []
    for route in route_results:
        if route["existence_connected"]:
            continue
        throat_id = route["throat_id"]
        components_for_throat = route["associated_component_ids"]
        candidate_pairs: list[tuple[dict[str, Any], dict[str, Any], float]] = []
        for endpoint_a in endpoint_items:
            for endpoint_b in endpoint_items:
                if endpoint_a["component_id"] == endpoint_b["component_id"]:
                    continue
                if (
                    endpoint_a["component_id"] not in components_for_throat
                    or endpoint_b["component_id"] not in components_for_throat
                ):
                    continue
                distance = math.hypot(
                    endpoint_a["x"] - endpoint_b["x"],
                    endpoint_a["y"] - endpoint_b["y"],
                )
                candidate_pairs.append((endpoint_a, endpoint_b, distance))
        if candidate_pairs:
            endpoint_a, endpoint_b, separation = min(
                candidate_pairs, key=lambda item: item[2]
            )
        else:
            endpoint_a = endpoint_b = None
            separation = None

        if endpoint_a is not None and endpoint_b is not None:
            point_a_xy = (float(endpoint_a["x"]), float(endpoint_a["y"]))
            point_b_xy = (float(endpoint_b["x"]), float(endpoint_b["y"]))
            location = (
                (point_a_xy[0] + point_b_xy[0]) / 2.0,
                (point_a_xy[1] + point_b_xy[1]) / 2.0,
            )
            gap, gap_distance = _nearest_gap(connections, throat_id, location)
            corridor = _raw_corridor_evidence(
                raw_mask, point_a_xy, point_b_xy
            )
            noise_in_corridor = _raw_corridor_evidence(
                noise_mask, point_a_xy, point_b_xy
            )
            gap_cut_in_corridor = _raw_corridor_evidence(
                gap_cut_mask, point_a_xy, point_b_xy
            )
            raw_path = shortest_path(raw_mask, (endpoint_a["y"], endpoint_a["x"]),
                                     (endpoint_b["y"], endpoint_b["x"]))
            truth_path = shortest_path(
                signal_truth, (endpoint_a["y"], endpoint_a["x"]),
                (endpoint_b["y"], endpoint_b["x"])
            )

            gap_match = False
            if gap is not None and gap_distance is not None:
                gap_radius = max(8.0, float(gap["length_px"]) / 2.0 + se_scale)
                gap_match = gap_distance <= gap_radius

            if gap_match:
                cause_code = "ORIGINAL_MASK_GAP"
                cause_zh = "原始掩膜缺口"
                reason_zh = (
                    "断裂位置与注入缺口中心吻合；原始掩膜在缺口带内存在连续空白，"
                    "半填噪点被开运算清除后未形成跨缺口连接。"
                )
            elif truth_path is not None and signal_truth is not None:
                cause_code = "SE_SCALE_INAPPROPRIATE"
                cause_zh = "结构元素尺度不当"
                reason_zh = (
                    "真值结构在该断点两侧连续，但当前开运算尺度削断了细长喉道；"
                    "应减小结构元素或改用保方向的结构元素。"
                )
            else:
                cause_code = "NOISE_RESIDUE"
                cause_zh = "噪点残留"
                reason_zh = (
                    "断点附近存在未被真值结构覆盖的噪点支撑，骨架未获得连续"
                    "单位宽路径，需复核噪点清理。"
                )

            breaks.append(
                {
                    "event_id": f"BRK{len(breaks) + 1}",
                    "kind": "break",
                    "route_id": route["route_id"],
                    "throat_id": throat_id,
                    "component_ids": [endpoint_a["component_id"], endpoint_b["component_id"]],
                    "endpoint_a": endpoint_a,
                    "endpoint_b": endpoint_b,
                    "location_xy": [round(location[0], 2), round(location[1], 2)],
                    "separation_px": round(separation, 2) if separation is not None else None,
                    "declared_gap": gap,
                    "attribution": {
                        "code": cause_code,
                        "label_zh": cause_zh,
                        "reason_zh": reason_zh,
                        "evidence": {
                            "gap_center_distance_px": (
                                round(gap_distance, 2)
                                if gap_distance is not None
                                else None
                            ),
                            "raw_corridor": corridor,
                            "noise_in_corridor": noise_in_corridor,
                            "gap_cut_in_corridor": gap_cut_in_corridor,
                            "raw_connection_across_break": raw_path is not None,
                            "raw_connection_length_px": (
                                round(path_length(raw_path), 2)
                                if raw_path is not None
                                else None
                            ),
                            "truth_signal_connection_across_break": truth_path is not None,
                            "current_se_scale": se_scale,
                        },
                    },
                }
            )
        else:
            breaks.append(
                {
                    "event_id": f"BRK{len(breaks) + 1}",
                    "kind": "break",
                    "route_id": route["route_id"],
                    "throat_id": throat_id,
                    "component_ids": components_for_throat,
                    "endpoint_a": None,
                    "endpoint_b": None,
                    "location_xy": None,
                    "separation_px": None,
                    "declared_gap": None,
                    "attribution": {
                        "code": "NOISE_RESIDUE",
                        "label_zh": "噪点残留",
                        "reason_zh": "未找到可配对的骨架端点，需复核噪点与喉道掩膜。",
                        "evidence": {"current_se_scale": se_scale},
                    },
                }
            )
    return breaks


def detect_false_connections(
    skeleton: np.ndarray,
    labels: np.ndarray,
    connections: dict[str, Any],
    component_structures: dict[str, dict[str, Any]],
    raw_mask: np.ndarray,
    signal_truth: np.ndarray,
    noise_mask: np.ndarray,
    gap_cut_mask: np.ndarray,
    se_scale: int,
) -> list[dict[str, Any]]:
    throat_by_id = {throat["throat_id"]: throat for throat in connections["throats"]}
    route_truth_component = {
        route["throat_id"]: route["truth_component"] for route in connections["routes"]
    }
    events: list[dict[str, Any]] = []
    for component_id, structure in component_structures.items():
        throat_ids = [item["throat_id"] for item in structure["throats"]]
        truth_components = {
            route_truth_component[throat_id] for throat_id in throat_ids
        }
        if len(truth_components) < 2:
            continue
        component_truth_ids = sorted(truth_components)
        cross_pairs = []
        for index, throat_a in enumerate(throat_ids):
            for throat_b in throat_ids[index + 1 :]:
                if route_truth_component[throat_a] != route_truth_component[throat_b]:
                    cross_pairs.append((throat_a, throat_b))
        if not cross_pairs:
            continue

        best_path = None
        best_pair = None
        best_points = None
        component_branchpoints = [
            (item["y"], item["x"])
            for item in _branchpoints(skeleton)
            if _component_id(labels, item["y"], item["x"]) == component_id
        ]
        for throat_a, throat_b in cross_pairs:
            polyline_a = [
                (float(x), float(y))
                for x, y in throat_by_id[throat_a]["centerline_px"]
            ]
            polyline_b = [
                (float(x), float(y))
                for x, y in throat_by_id[throat_b]["centerline_px"]
            ]
            threshold = max(
                float(throat_by_id[throat_a]["width_px"]),
                float(throat_by_id[throat_b]["width_px"]),
            ) / 2.0 + 2.0
            branch_candidates: list[
                tuple[float, list[tuple[int, int]], tuple[int, int], tuple[int, int]]
            ] = []
            for index, branch_a in enumerate(component_branchpoints):
                for branch_b in component_branchpoints[index + 1 :]:
                    branch_path = shortest_path(skeleton, branch_a, branch_b)
                    if branch_path is None:
                        continue
                    off_truth = sum(
                        1 for y, x in branch_path if not signal_truth[y, x]
                    )
                    if off_truth < 2:
                        continue
                    start_xy = (float(branch_a[1]), float(branch_a[0]))
                    end_xy = (float(branch_b[1]), float(branch_b[0]))
                    distance_start_a = _distance_to_polyline_xy(start_xy, polyline_a)
                    distance_start_b = _distance_to_polyline_xy(start_xy, polyline_b)
                    distance_end_a = _distance_to_polyline_xy(end_xy, polyline_a)
                    distance_end_b = _distance_to_polyline_xy(end_xy, polyline_b)
                    separated = (
                        distance_start_a <= threshold + 2.0
                        and distance_end_b <= threshold + 2.0
                    ) or (
                        distance_start_b <= threshold + 2.0
                        and distance_end_a <= threshold + 2.0
                    )
                    if separated:
                        branch_candidates.append(
                            (path_length(branch_path), branch_path, branch_a, branch_b)
                        )
            if branch_candidates:
                _, path, point_a, point_b = min(
                    branch_candidates, key=lambda item: item[0]
                )
            else:
                path, point_a, point_b = _nearest_path_between_pixels(
                    skeleton,
                    labels,
                    component_id,
                    polyline_a,
                    polyline_b,
                    threshold,
                )
            if path is not None and (
                best_path is None or path_length(path) < path_length(best_path)
            ):
                best_path = path
                best_pair = (throat_a, throat_b)
                best_points = (point_a, point_b)
        if best_path is None or best_pair is None or best_points is None:
            continue

        location = _midpoint_of_path(best_path)
        off_truth_pixels = sum(
            1 for y, x in best_path if not signal_truth[y, x]
        )
        raw_noise_pixels = sum(
            1 for y, x in best_path if noise_mask[y, x]
        )
        gap_pixels = sum(
            1 for y, x in best_path if gap_cut_mask[y, x]
        )
        point_a_xy = (float(best_points[0][1]), float(best_points[0][0]))
        point_b_xy = (float(best_points[1][1]), float(best_points[1][0]))
        raw_corridor = _raw_corridor_evidence(
            raw_mask, point_a_xy, point_b_xy, half_width=2
        )
        noise_corridor = _raw_corridor_evidence(
            noise_mask, point_a_xy, point_b_xy, half_width=2
        )
        gap_corridor = _raw_corridor_evidence(
            gap_cut_mask, point_a_xy, point_b_xy, half_width=2
        )

        if gap_pixels > 0:
            cause_code = "ORIGINAL_MASK_GAP"
            cause_zh = "原始掩膜缺口"
            reason_zh = (
                "伪连接路径穿过原始缺口带，闭运算/噪点填充把本应断开的两段喉道"
                "重新桥接。"
            )
        elif raw_noise_pixels > 0 or off_truth_pixels > 0:
            cause_code = "NOISE_RESIDUE"
            cause_zh = "噪点残留"
            reason_zh = (
                "两条真值上分离的喉道被同一骨架分量串联；连接路径位于真值结构"
                "之外且由原始噪点带支撑，说明开运算未消除足够尺度的成片噪点。"
            )
        else:
            cause_code = "SE_SCALE_INAPPROPRIATE"
            cause_zh = "结构元素尺度不当"
            reason_zh = (
                "真值结构本身未连成该路径，当前闭运算结构元素跨过两条喉道边缘"
                "缝隙形成了额外桥接。"
            )

        # Record branch pixels close to the false bridge for audit.
        branchpoints = []
        for branchpoint in _branchpoints(skeleton):
            if min(
                math.hypot(branchpoint["x"] - x, branchpoint["y"] - y)
                for y, x in best_path
            ) <= 2.0:
                branchpoints.append(branchpoint)

        events.append(
            {
                "event_id": f"FC{len(events) + 1}",
                "kind": "false_connection",
                "component_id": component_id,
                "throat_ids": list(best_pair),
                "truth_component_ids": component_truth_ids,
                "location_xy": [round(location[0], 2), round(location[1], 2)],
                "bridge_path_length_px": round(path_length(best_path), 2),
                "bridge_path_pixel_count": len(best_path),
                "bridge_path_start_xy": [int(best_points[0][1]), int(best_points[0][0])],
                "bridge_path_end_xy": [int(best_points[1][1]), int(best_points[1][0])],
                "nearby_branchpoints": branchpoints,
                "attribution": {
                    "code": cause_code,
                    "label_zh": cause_zh,
                    "reason_zh": reason_zh,
                    "evidence": {
                        "off_truth_path_pixels": off_truth_pixels,
                        "raw_noise_path_pixels": raw_noise_pixels,
                        "gap_cut_path_pixels": gap_pixels,
                        "raw_corridor": raw_corridor,
                        "noise_corridor": noise_corridor,
                        "gap_cut_corridor": gap_corridor,
                        "current_se_scale": se_scale,
                        "declared_noise_bridge": connections.get(
                            "noise_generation", {}
                        ).get("noise_bridge"),
                    },
                },
            }
        )
    return events


def _branchpoints(skeleton: np.ndarray) -> list[dict[str, Any]]:
    from .masks import degree_at

    return [
        {"x": int(x), "y": int(y), "degree": degree_at(skeleton, int(y), int(x))}
        for y, x in np.argwhere(skeleton)
        if degree_at(skeleton, int(y), int(x)) >= 3
    ]


def build_topology_diff(
    connections: dict[str, Any],
    route_results: list[dict[str, Any]],
    breaks: list[dict[str, Any]],
    false_connections: list[dict[str, Any]],
    endpoint_ownership_mismatches: list[dict[str, Any]],
) -> dict[str, Any]:
    missing = []
    extra = []
    for route in route_results:
        if route["existence_connected"]:
            continue
        break_event = next(
            (
                event
                for event in breaks
                if event["route_id"] == route["route_id"]
            ),
            None,
        )
        missing.append(
            {
                "item_id": f"TD-MISSING-{route['route_id']}",
                "kind": "missing_connection",
                "route_id": route["route_id"],
                "throat_id": route["throat_id"],
                "pore_a": route["pore_a"],
                "pore_b": route["pore_b"],
                "truth_component_id": route["truth_component_id"],
                "associated_component_ids": route["associated_component_ids"],
                "event_id": break_event["event_id"] if break_event else None,
                "location_xy": break_event["location_xy"] if break_event else None,
            }
        )

    for event in false_connections:
        extra.append(
            {
                "item_id": f"TD-EXTRA-{event['event_id']}",
                "kind": "extra_connection",
                "component_id": event["component_id"],
                "throat_ids": event["throat_ids"],
                "truth_component_ids": event["truth_component_ids"],
                "event_id": event["event_id"],
                "location_xy": event["location_xy"],
                "bridge_path_length_px": event["bridge_path_length_px"],
            }
        )

    items = missing + extra + endpoint_ownership_mismatches
    return {
        "schema_version": "1.0",
        "sample_id": connections["sample_id"],
        "truth_route_count": connections["expected_route_count"],
        "items": items,
        "missing_connections": missing,
        "extra_connections": extra,
        "endpoint_ownership_mismatches": endpoint_ownership_mismatches,
        "summary": {
            "missing_connection_count": len(missing),
            "extra_connection_count": len(extra),
            "endpoint_ownership_mismatch_count": len(
                endpoint_ownership_mismatches
            ),
            "total_item_count": len(items),
        },
    }
