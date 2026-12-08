from __future__ import annotations

import itertools
import math
from typing import Any, Sequence

import numpy as np

from dental_morph.common import (
    RESIDUAL_THRESHOLD,
    mean_or_zero,
    run_length_encode,
    stable_float,
)


def _feature_sequences(
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    view_id: str,
    feature_type: str,
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    output: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for feature in view_features.get(view_id, {}).get(feature_type, []):
        side_key = feature["side"] or "outer"
        key = (feature["tooth_id"], side_key)
        output.setdefault(key, []).append(feature)
    for key in output:
        output[key].sort(key=lambda item: (item["sequence_index"], item["image_y"], item["image_x"]))
    return output


def _point_cost(
    source: dict[str, Any],
    target: dict[str, Any],
    source_index: int,
    target_index: int,
) -> float:
    curvature_distance = abs(source["curvature"] - target["curvature"]) / 0.08
    texture_distance = (
        abs(source["texture_mean"] - target["texture_mean"]) / 34.0
        + abs(source["texture_std"] - target["texture_std"]) / 12.0
        + abs(source["texture_gradient"] - target["texture_gradient"]) / 9.0
    ) / 3.0
    geometry_distance = math.hypot(source["arch_x"] - target["arch_x"], source["arch_y"] - target["arch_y"]) / 95.0
    index_distance = abs(source_index - target_index) / max(1, len(source), len(target))
    return 0.34 * curvature_distance + 0.28 * texture_distance + 0.16 * index_distance + 0.22 * geometry_distance


def _dtw_align(
    source_sequence: Sequence[dict[str, Any]],
    target_sequence: Sequence[dict[str, Any]],
    band: int = 4,
) -> tuple[list[tuple[int, int, float]], float]:
    source_length = len(source_sequence)
    target_length = len(target_sequence)
    costs = np.zeros((source_length, target_length), dtype=float)
    for source_index, source_point in enumerate(source_sequence):
        for target_index, target_point in enumerate(target_sequence):
            costs[source_index, target_index] = _point_cost(
                source_point,
                target_point,
                source_index,
                target_index,
            )
    accumulated = np.full((source_length, target_length), np.inf, dtype=float)
    accumulated[0, 0] = costs[0, 0]
    for source_index in range(source_length):
        for target_index in range(target_length):
            if source_index == 0 and target_index == 0:
                continue
            if abs(source_index - target_index) > band:
                continue
            candidates = []
            if source_index > 0:
                candidates.append(accumulated[source_index - 1, target_index])
            if target_index > 0:
                candidates.append(accumulated[source_index, target_index - 1])
            if source_index > 0 and target_index > 0:
                candidates.append(accumulated[source_index - 1, target_index - 1])
            best_previous = min(candidates) if candidates else math.inf
            if math.isfinite(best_previous):
                accumulated[source_index, target_index] = costs[source_index, target_index] + best_previous
    path: list[tuple[int, int, float]] = []
    source_index = source_length - 1
    target_index = target_length - 1
    if not math.isfinite(accumulated[source_index, target_index]):
        return [], math.inf
    while source_index >= 0 and target_index >= 0:
        path.append((source_index, target_index, float(costs[source_index, target_index])))
        if source_index == 0 and target_index == 0:
            break
        candidates = []
        if source_index > 0:
            candidates.append((accumulated[source_index - 1, target_index], source_index - 1, target_index))
        if target_index > 0:
            candidates.append((accumulated[source_index, target_index - 1], source_index, target_index - 1))
        if source_index > 0 and target_index > 0:
            candidates.append((accumulated[source_index - 1, target_index - 1], source_index - 1, target_index - 1))
        finite_candidates = [item for item in candidates if math.isfinite(item[0])]
        if not finite_candidates:
            break
        _, source_index, target_index = min(finite_candidates, key=lambda item: (item[0], item[1], item[2]))
    path.reverse()
    return path, float(accumulated[source_length - 1, target_length - 1])


def _match_record(
    *,
    pair_id: str,
    view_a: str,
    view_b: str,
    tooth_id: str,
    side: str,
    method: str,
    source_index: int,
    target_index: int,
    source: dict[str, Any],
    target: dict[str, Any],
    point_cost: float,
) -> dict[str, Any]:
    descriptor_distance = point_cost
    geometric_distance = math.hypot(source["arch_x"] - target["arch_x"], source["arch_y"] - target["arch_y"])
    residual = point_cost + geometric_distance / 160.0
    return {
        "pair_id": pair_id,
        "view_a": view_a,
        "view_b": view_b,
        "tooth_id": tooth_id,
        "side": side,
        "method": method,
        "source_index": int(source_index),
        "target_index": int(target_index),
        "source_image_x": source["image_x"],
        "source_image_y": source["image_y"],
        "target_image_x": target["image_x"],
        "target_image_y": target["image_y"],
        "source_arch_x": source["arch_x"],
        "source_arch_y": source["arch_y"],
        "target_arch_x": target["arch_x"],
        "target_arch_y": target["arch_y"],
        "descriptor_distance": stable_float(descriptor_distance, 6),
        "geometric_distance": stable_float(geometric_distance, 5),
        "residual": stable_float(residual, 6),
        "high_residual": False,
        "conflict": False,
        "status": "retained",
    }


def _mark_conflicts(matches: list[dict[str, Any]]) -> None:
    source_usage: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    target_usage: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for match in matches:
        source_usage.setdefault((match["tooth_id"], match["side"], match["source_index"]), []).append(match)
        target_usage.setdefault((match["tooth_id"], match["side"], match["target_index"]), []).append(match)
    for records in source_usage.values():
        if len(records) > 1:
            for match in records:
                match["conflict"] = True
    for records in target_usage.values():
        if len(records) > 1:
            for match in records:
                match["conflict"] = True
    for match in matches:
        if match["conflict"]:
            match["status"] = "conflict_retained"


def match_views(
    view_ids: Sequence[str],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    coverage_by_view: dict[str, np.ndarray],
    *,
    residual_threshold: float = RESIDUAL_THRESHOLD,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered_views = sorted(view_ids)
    sequences: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = {}
    contact_groups: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for view_id in ordered_views:
        sequences[view_id] = _feature_sequences(view_features, view_id, "proximal")
        contact_groups[view_id] = {}
        for feature in view_features.get(view_id, {}).get("contact", []):
            contact_groups[view_id].setdefault(feature["tooth_id"], []).append(feature)

    pair_summaries: list[dict[str, Any]] = []
    all_matches: list[dict[str, Any]] = []
    for view_a, view_b in itertools.combinations(ordered_views, 2):
        pair_id = f"PAIR_{view_a}_{view_b}"
        overlap = coverage_by_view[view_a] & coverage_by_view[view_b]
        overlap_pixel_count = int(np.count_nonzero(overlap))
        overlap_runs = run_length_encode(overlap) if overlap_pixel_count else []
        matches: list[dict[str, Any]] = []
        common_keys = sorted(set(sequences[view_a]) & set(sequences[view_b]))
        for tooth_id, side in common_keys:
            source_sequence = sequences[view_a][(tooth_id, side)]
            target_sequence = sequences[view_b][(tooth_id, side)]
            if len(source_sequence) < 3 or len(target_sequence) < 3:
                continue
            path, path_cost = _dtw_align(source_sequence, target_sequence)
            if not path:
                continue
            for source_index, target_index, point_cost in path:
                matches.append(
                    _match_record(
                        pair_id=pair_id,
                        view_a=view_a,
                        view_b=view_b,
                        tooth_id=tooth_id,
                        side=side,
                        method="sequence_dtw",
                        source_index=source_index,
                        target_index=target_index,
                        source=source_sequence[source_index],
                        target=target_sequence[target_index],
                        point_cost=point_cost,
                    )
                )
            for source_index, target_index, _ in path:
                alternatives = []
                for alternative_index in range(max(0, target_index - 2), min(len(target_sequence), target_index + 3)):
                    if alternative_index == target_index:
                        continue
                    alternative_cost = _point_cost(
                        source_sequence[source_index],
                        target_sequence[alternative_index],
                        source_index,
                        alternative_index,
                    )
                    if alternative_cost <= max(0.24, 0.72 * path_cost / max(1, len(path)) + 0.10):
                        alternatives.append((alternative_cost, alternative_index))
                if alternatives:
                    best_cost, best_index = min(alternatives)
                    matches.append(
                        _match_record(
                            pair_id=pair_id,
                            view_a=view_a,
                            view_b=view_b,
                            tooth_id=tooth_id,
                            side=side,
                            method="local_geometry",
                            source_index=source_index,
                            target_index=best_index,
                            source=source_sequence[source_index],
                            target=target_sequence[best_index],
                            point_cost=best_cost,
                        )
                    )
        common_contact_teeth = sorted(set(contact_groups[view_a]) & set(contact_groups[view_b]))
        for tooth_id in common_contact_teeth:
            source_contacts = sorted(contact_groups[view_a][tooth_id], key=lambda item: item["arch_x"])
            target_contacts = sorted(contact_groups[view_b][tooth_id], key=lambda item: item["arch_x"])
            for source_index, source_point in enumerate(source_contacts):
                distances = [
                    (
                        math.hypot(source_point["arch_x"] - target_point["arch_x"], source_point["arch_y"] - target_point["arch_y"]),
                        target_index,
                    )
                    for target_index, target_point in enumerate(target_contacts)
                ]
                if not distances:
                    continue
                distance, target_index = min(distances)
                if distance <= 25.0:
                    matches.append(
                        _match_record(
                            pair_id=pair_id,
                            view_a=view_a,
                            view_b=view_b,
                            tooth_id=tooth_id,
                            side="contact",
                            method="contact_proximity",
                            source_index=source_index,
                            target_index=target_index,
                            source=source_point,
                            target=target_contacts[target_index],
                            point_cost=distance / 100.0,
                        )
                    )
        for match in matches:
            match["high_residual"] = bool(match["residual"] > residual_threshold)
            if match["high_residual"] and not match["conflict"]:
                match["status"] = "high_residual"
        _mark_conflicts(matches)
        all_matches.extend(matches)
        residuals = [match["residual"] for match in matches]
        pair_summaries.append(
            {
                "pair_id": pair_id,
                "view_a": view_a,
                "view_b": view_b,
                "status": "matched" if matches else "overlap_without_local_match",
                "coverage_overlap_pixels": overlap_pixel_count,
                "coverage_overlap_runs": overlap_runs,
                "match_count": len(matches),
                "sequence_match_count": sum(1 for match in matches if match["method"] == "sequence_dtw"),
                "local_match_count": sum(1 for match in matches if match["method"] == "local_geometry"),
                "contact_match_count": sum(1 for match in matches if match["method"] == "contact_proximity"),
                "mean_residual": stable_float(mean_or_zero(residuals), 6),
                "max_residual": stable_float(max(residuals) if residuals else 0.0, 6),
                "high_residual_count": sum(1 for match in matches if match["high_residual"]),
                "conflict_count": sum(1 for match in matches if match["conflict"]),
                "residual_threshold": residual_threshold,
                "flattened_matches": True,
            }
        )
    return all_matches, pair_summaries


def build_source_match_statistics(matches: Sequence[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    statistics: dict[tuple[str, str, str], dict[str, Any]] = {}
    for match in matches:
        if match["side"] == "contact":
            continue
        for view_id, prefix in ((match["view_a"], "source"), (match["view_b"], "target")):
            key = (view_id, match["tooth_id"], match["side"])
            bucket = statistics.setdefault(
                key,
                {"residuals": [], "conflicts": 0, "high_residuals": 0, "match_count": 0},
            )
            bucket["residuals"].append(match["residual"])
            bucket["conflicts"] += int(match["conflict"])
            bucket["high_residuals"] += int(match["high_residual"])
            bucket["match_count"] += 1
    for bucket in statistics.values():
        residuals = bucket.pop("residuals")
        bucket["mean_residual"] = stable_float(mean_or_zero(residuals), 6)
        bucket["min_residual"] = stable_float(min(residuals) if residuals else 0.0, 6)
        bucket["representative_residual"] = bucket["min_residual"]
        bucket["match_weight"] = stable_float(math.exp(-bucket["representative_residual"] / 0.30), 6)
    return statistics
