from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Sequence

import numpy as np

from .config import PipelineConfig
from .geometry import layer_id_from_z, nearest_primitive, primitive_z_min
from .voxel import VoxelData


def deviation_report(mesh: Dict[str, np.ndarray], cfg: PipelineConfig, n_layers: int) -> Dict[str, Any]:
    layers = mesh["vertex_layer"]
    absolute = mesh["abs_distance"]
    signed = mesh["signed_distance"]
    components = mesh["vertex_component"]
    structures = mesh["vertex_structure"]
    segments = mesh["vertex_segment"]

    layer_summary: List[Dict[str, Any]] = []
    anomaly_items: List[Dict[str, Any]] = []
    over_layer_ids: List[int] = []

    for layer in range(n_layers):
        layer_mask = layers == layer
        count = int(np.sum(layer_mask))
        if count == 0:
            layer_summary.append(
                {
                    "layer": layer,
                    "layer_z": float(layer * cfg.layer_height),
                    "vertex_count": 0,
                    "rms_signed_distance": 0.0,
                    "max_abs_deviation": 0.0,
                    "over_tolerance": False,
                    "over_vertex_count": 0,
                    "over_ratio": 0.0,
                }
            )
            continue
        layer_abs = absolute[layer_mask]
        layer_signed = signed[layer_mask]
        rms = float(np.sqrt(np.mean(layer_signed * layer_signed)))
        maximum = float(np.max(layer_abs))
        over_mask = layer_mask & (absolute > cfg.tolerance)
        over_count = int(np.sum(over_mask))
        over_ratio = float(over_count / count)
        is_over = maximum > cfg.tolerance
        if is_over:
            over_layer_ids.append(layer)
        layer_summary.append(
            {
                "layer": layer,
                "layer_z": float(layer * cfg.layer_height),
                "vertex_count": count,
                "rms_signed_distance": rms,
                "max_abs_deviation": maximum,
                "over_tolerance": bool(is_over),
                "over_vertex_count": over_count,
                "over_ratio": over_ratio,
            }
        )

        if is_over:
            for component_id in sorted(set(str(value) for value in components[over_mask])):
                component_over_mask = over_mask & (components == component_id)
                component_over_count = int(np.sum(component_over_mask))
                if component_over_count == 0:
                    continue
                structure_votes = defaultdict(int)
                segment_votes = defaultdict(int)
                for structure_id, segment_id in zip(structures[component_over_mask], segments[component_over_mask]):
                    structure_votes[str(structure_id)] += 1
                    segment_votes[str(segment_id)] += 1
                anomaly_items.append(
                    {
                        "layer": int(layer),
                        "layer_z": float(layer * cfg.layer_height),
                        "component_id": component_id,
                        "structure_id": max(structure_votes, key=structure_votes.get),
                        "segment_id": max(segment_votes, key=segment_votes.get),
                        "over_vertex_count": component_over_count,
                        "layer_vertex_count": count,
                        "over_ratio_in_layer": float(component_over_count / count),
                        "layer_over_vertex_count": over_count,
                        "layer_over_ratio": over_ratio,
                        "max_abs_deviation": float(np.max(absolute[component_over_mask])),
                        "tolerance": float(cfg.tolerance),
                    }
                )
    anomaly_items.sort(key=lambda item: (item["layer"], item["component_id"]))
    return {
        "layer_summary": layer_summary,
        "anomaly_layers": anomaly_items,
        "over_layer_ids": sorted(set(over_layer_ids)),
        "tolerance": float(cfg.tolerance),
    }


def _layer_center_stats(vertices: np.ndarray, layer_mask: np.ndarray, layer: int, h: float) -> Dict[str, float]:
    subset = vertices[layer_mask]
    if len(subset) == 0:
        return {}
    return {
        "layer": int(layer),
        "count": int(len(subset)),
        "z_mean": float(np.mean(subset[:, 2])),
        "z_min": float(np.min(subset[:, 2])),
        "z_max": float(np.max(subset[:, 2])),
        "center_x_bbox": float((np.min(subset[:, 0]) + np.max(subset[:, 0])) / 2.0),
        "center_y_bbox": float((np.min(subset[:, 1]) + np.max(subset[:, 1])) / 2.0),
        "center_x_mean": float(np.mean(subset[:, 0])),
        "center_y_mean": float(np.mean(subset[:, 1])),
    }


def detect_structure_actions(
    mesh: Dict[str, np.ndarray],
    vox: VoxelData,
    sample: Dict[str, Any],
    cfg: PipelineConfig,
) -> Dict[str, Any]:
    h = float(cfg.layer_height)
    actions: List[Dict[str, Any]] = []
    action_counter = 0

    support_segments = sorted(
        {str(primitive["segment_id"]) for primitive in sample["primitives"] if primitive["role"] == "support"}
    )
    primitive_by_id = {str(primitive["id"]): primitive for primitive in sample["primitives"]}
    for segment in support_segments:
        segment_mask = mesh["vertex_segment"] == segment
        if not np.any(segment_mask):
            continue
        stats_by_layer: Dict[int, Dict[str, float]] = {}
        for layer in sorted(set(int(value) for value in mesh["vertex_layer"][segment_mask])):
            stats = _layer_center_stats(mesh["vertices"], segment_mask & (mesh["vertex_layer"] == layer), layer, h)
            if stats:
                stats_by_layer[layer] = stats
        ordered_layers = sorted(stats_by_layer)
        for previous_layer, current_layer in zip(ordered_layers[:-1], ordered_layers[1:]):
            previous = stats_by_layer[previous_layer]
            current = stats_by_layer[current_layer]
            vertical_spacing = abs(current["z_mean"] - previous["z_mean"])
            vertical_gap = max(0.0, current["z_min"] - previous["z_max"])
            horizontal_shift = float(
                np.hypot(
                    current["center_x_bbox"] - previous["center_x_bbox"],
                    current["center_y_bbox"] - previous["center_y_bbox"],
                )
            )
            gap_limit = h + float(cfg.layer_gap_tolerance)
            if vertical_spacing > gap_limit or vertical_gap > 0.25:
                action_counter += 1
                actions.append(
                    {
                        "action_id": f"ACT-{action_counter:03d}",
                        "segment_id": segment,
                        "structure_id": segment,
                        "start_layer": int(previous_layer),
                        "end_layer": int(current_layer),
                        "judgement_type": "layer_gap",
                        "judgement_cn": "层间空隙",
                        "measured_value": round(vertical_spacing, 4),
                        "threshold": round(h, 4),
                        "vertical_gap_span": round(vertical_gap, 4),
                        "horizontal_shift": round(horizontal_shift, 4),
                        "evidence": {
                            "previous_z_mean": previous["z_mean"],
                            "current_z_mean": current["z_mean"],
                            "previous_z_max": previous["z_max"],
                            "current_z_min": current["z_min"],
                        },
                        "recommendation": "调整层高并按该层区间重切片/补扫；若结构断开则在空隙处增加支撑。",
                    }
                )
            if horizontal_shift > float(cfg.overhang_threshold):
                action_counter += 1
                actions.append(
                    {
                        "action_id": f"ACT-{action_counter:03d}",
                        "segment_id": segment,
                        "structure_id": segment,
                        "start_layer": int(previous_layer),
                        "end_layer": int(current_layer),
                        "judgement_type": "horizontal_offset",
                        "judgement_cn": "水平偏移悬空",
                        "measured_value": round(horizontal_shift, 4),
                        "threshold": round(float(cfg.overhang_threshold), 4),
                        "vertical_spacing": round(vertical_spacing, 4),
                        "evidence": {
                            "previous_center": [previous["center_x_bbox"], previous["center_y_bbox"]],
                            "current_center": [current["center_x_bbox"], current["center_y_bbox"]],
                        },
                        "recommendation": "在偏移后的悬伸/支撑段下方增加支撑，并复核转角切片公差。",
                    }
                )

        part_records = []
        for primitive in sample["primitives"]:
            if primitive.get("segment_id") != segment or primitive["role"] != "support":
                continue
            structure_id = str(primitive["id"])
            part_mask = segment_mask & (mesh["vertex_structure"] == structure_id)
            if not np.any(part_mask):
                continue
            part_vertices = mesh["vertices"][part_mask]
            part_layers = mesh["vertex_layer"][part_mask]
            layer_centers = []
            layer_counts: Dict[int, int] = {}
            for layer_value in np.unique(part_layers):
                layer_mask = part_layers == layer_value
                layer_counts[int(layer_value)] = int(np.sum(layer_mask))
                layer_vertices = part_vertices[layer_mask]
                if len(layer_vertices) >= 3:
                    layer_centers.append(
                        [
                            (float(np.min(layer_vertices[:, 0])) + float(np.max(layer_vertices[:, 0]))) / 2.0,
                            (float(np.min(layer_vertices[:, 1])) + float(np.max(layer_vertices[:, 1]))) / 2.0,
                        ]
                    )
            if layer_centers:
                center_xy = np.median(np.asarray(layer_centers), axis=0)
            else:
                center_xy = np.median(part_vertices[:, :2], axis=0)
            params = primitive["params"]
            z_order = primitive_z_min(primitive)
            max_layer_count = max(layer_counts.values(), default=1)
            core_count_threshold = max(12, int(0.25 * max_layer_count))
            core_layers = [layer for layer, count in layer_counts.items() if count >= core_count_threshold]
            robust_min_layer = int(min(core_layers)) if core_layers else int(np.min(part_layers))
            robust_max_layer = int(max(core_layers)) if core_layers else int(np.max(part_layers))
            part_records.append(
                {
                    "structure_id": structure_id,
                    "z_order": z_order,
                    "center_x": float(center_xy[0]),
                    "center_y": float(center_xy[1]),
                    "min_layer": int(np.min(part_layers)),
                    "max_layer": int(np.max(part_layers)),
                    "robust_min_layer": robust_min_layer,
                    "robust_max_layer": robust_max_layer,
                    "layer_counts": layer_counts,
                }
            )
        part_records.sort(key=lambda item: item["z_order"])
        for lower_part, upper_part in zip(part_records[:-1], part_records[1:]):
            part_shift = float(
                np.hypot(
                    upper_part["center_x"] - lower_part["center_x"],
                    upper_part["center_y"] - lower_part["center_y"],
                )
            )
            if part_shift > float(cfg.overhang_threshold):
                action_counter += 1
                actions.append(
                    {
                        "action_id": f"ACT-{action_counter:03d}",
                        "segment_id": segment,
                        "structure_id": f"{lower_part['structure_id']}->{upper_part['structure_id']}",
                    "start_layer": int(lower_part["robust_max_layer"]),
                    "end_layer": int(upper_part["robust_min_layer"]),
                        "judgement_type": "horizontal_offset",
                        "judgement_cn": "水平偏移悬空",
                        "measured_value": round(part_shift, 4),
                        "threshold": round(float(cfg.overhang_threshold), 4),
                        "vertical_spacing": 0.0,
                        "evidence": {
                            "lower_part": lower_part,
                            "upper_part": upper_part,
                        },
                        "recommendation": "在偏移后的悬伸/支撑段下方增加支撑，并复核转角切片公差。",
                    }
                )

    _, _, voxel_primitive_index = nearest_primitive(vox.centers, sample["primitives"])
    support_voxel_mask = np.asarray(
        [sample["primitives"][int(index)]["role"] == "support" for index in voxel_primitive_index]
    )
    support_voxel_points = vox.centers[support_voxel_mask]
    support_voxel_layers = vox.layer[support_voxel_mask]

    for primitive in sample["primitives"]:
        if primitive["role"] != "overhang" or "check_region" not in primitive:
            continue
        region = primitive["check_region"]
        start_layer = int(layer_id_from_z(np.array(region["z_min"]), h, cfg.layer_origin))
        below_layers = list(range(max(0, start_layer - int(cfg.lookback_layers)), start_layer))
        xy_mask = (
            (support_voxel_points[:, 0] >= region["x_min"] - 0.12)
            & (support_voxel_points[:, 0] <= region["x_max"] + 0.12)
            & (support_voxel_points[:, 1] >= region["y_min"] - 0.12)
            & (support_voxel_points[:, 1] <= region["y_max"] + 0.12)
        )
        layer_mask = np.isin(support_voxel_layers, np.asarray(below_layers, dtype=np.int64))
        counted_layers: Dict[int, int] = {}
        for layer_value in below_layers:
            counted_layers[str(layer_value)] = int(np.sum(xy_mask & layer_mask & (support_voxel_layers == layer_value)))
        support_voxel_count = int(np.sum(xy_mask & layer_mask))
        if support_voxel_count == 0:
            action_counter += 1
            actions.append(
                {
                    "action_id": f"ACT-{action_counter:03d}",
                    "segment_id": primitive["segment_id"],
                    "structure_id": primitive["id"],
                    "start_layer": int(start_layer),
                    "end_layer": int(layer_id_from_z(np.array(region["z_max"]), h, cfg.layer_origin)),
                    "judgement_type": "unsupported_overhang",
                    "judgement_cn": "无支撑悬伸",
                    "measured_value": support_voxel_count,
                    "threshold": 1,
                    "lookback_layers": int(cfg.lookback_layers),
                    "below_layers": below_layers,
                    "support_voxel_count_by_layer": counted_layers,
                    "check_region": region,
                    "recommendation": "在自由悬伸区下方增加支撑柱，或缩短悬伸长度/调整切片角度。",
                }
            )

    actions.sort(key=lambda item: (item["start_layer"], item["segment_id"], item["judgement_type"]))
    for index, action in enumerate(actions, start=1):
        action["action_id"] = f"ACT-{index:03d}"

    marker_matches: List[Dict[str, Any]] = []
    for marker in sample["manifest"].get("dangling_markers", []):
        matches = [
            action
            for action in actions
            if action["segment_id"] == marker["segment_id"] and action["judgement_type"] == marker["kind"]
        ]
        marker_matches.append(
            {
                "marker_id": marker["marker_id"],
                "segment_id": marker["segment_id"],
                "kind": marker["kind"],
                "expected_start_layer": marker["start_layer"],
                "detected": bool(matches),
                "action_ids": [action["action_id"] for action in matches],
                "start_layer_match": any(action["start_layer"] == marker["start_layer"] for action in matches),
            }
        )
    return {"actions": actions, "marker_matches": marker_matches}
