from __future__ import annotations

from collections import defaultdict
from typing import Any


def _key_item(item: dict[str, Any]) -> tuple[Any, ...]:
    kind = item["kind"]
    layer = item["layer_id"]
    if kind == "self_intersection":
        return (kind, layer, tuple(sorted(int(v) for v in item["segment_indices"])))
    if kind == "width_jump":
        return (
            kind,
            layer,
            int(item["path_segment_before"]),
            int(item["path_segment_after"]),
        )
    if kind == "coverage_gap":
        return (
            kind,
            layer,
            tuple(sorted(int(v) for v in item["segment_indices"])),
            str(item.get("reason")),
        )
    return (kind, layer)


def _segment_ids_for_item(item: dict[str, Any]) -> list[int]:
    if "segment_indices" in item:
        return sorted(int(v) for v in item["segment_indices"])
    before = item.get("path_segment_before")
    after = item.get("path_segment_after")
    if before is None and after is None:
        return []
    return sorted({int(v) for v in (before, after) if v is not None})


def compare_detections(
    after_detections: list[dict[str, Any]],
    before_detections: list[dict[str, Any]],
) -> dict[str, Any]:
    after_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    before_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in after_detections:
        after_by_key.setdefault(_key_item(item), item)
    for item in before_detections:
        before_by_key.setdefault(_key_item(item), item)

    differences = []
    for key, item in after_by_key.items():
        segment_indices = _segment_ids_for_item(item)
        if key in before_by_key:
            differences.append(
                {
                    "relation": "unchanged",
                    "kind": item["kind"],
                    "layer_id": item["layer_id"],
                    "segment_indices": segment_indices,
                    "after": item,
                    "before": before_by_key[key],
                }
            )
        else:
            differences.append(
                {
                    "relation": "new_after_deformation",
                    "kind": item["kind"],
                    "layer_id": item["layer_id"],
                    "segment_indices": segment_indices,
                    "after": item,
                    "before": None,
                }
            )
    for key, item in before_by_key.items():
        if key not in after_by_key:
            differences.append(
                {
                    "relation": "resolved_after_deformation",
                    "kind": item["kind"],
                    "layer_id": item["layer_id"],
                    "segment_indices": _segment_ids_for_item(item),
                    "after": None,
                    "before": item,
                }
            )

    per_segment: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"before": [], "after": [], "relations": []}
    )
    for item in before_detections:
        for segment_index in _segment_ids_for_item(item):
            per_segment[str(segment_index)]["before"].append(item)
    for item in after_detections:
        for segment_index in _segment_ids_for_item(item):
            per_segment[str(segment_index)]["after"].append(item)
    for difference in differences:
        for segment_index in difference["segment_indices"]:
            per_segment[str(segment_index)]["relations"].append(difference["relation"])
    for segment_index, value in per_segment.items():
        value["changed"] = bool(
            any(
                relation != "unchanged"
                for relation in value["relations"]
            )
            or len(value["before"]) != len(value["after"])
        )

    counts = {
        "before_total": len(before_detections),
        "after_total": len(after_detections),
        "new": sum(1 for item in differences if item["relation"] == "new_after_deformation"),
        "resolved": sum(
            1 for item in differences if item["relation"] == "resolved_after_deformation"
        ),
        "unchanged": sum(1 for item in differences if item["relation"] == "unchanged"),
    }
    return {
        "schema": "before_after_detection_difference_v1",
        "counts": counts,
        "differences": differences,
        "per_segment": dict(sorted(per_segment.items(), key=lambda item: int(item[0]))),
        "materially_changed_segments": sorted(
            int(index)
            for index, value in per_segment.items()
            if value["changed"]
        ),
    }
