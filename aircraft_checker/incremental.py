"""Incremental recomputation using dependency-closed affected subtrees."""

from __future__ import annotations

import copy
import math
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Set, Tuple

from .analysis import (
    analyze_model,
    compare_snapshots,
    dangling_entries,
    detect_connectivity_conflicts,
    recompute_support_subset,
    snapshot_from_analysis,
)
from .errors import BusinessError, issue
from .model import AssemblyModel, load_model_data, model_to_data


def _validate_vector(value: Any, path: str) -> List[float]:
    if not isinstance(value, list) or len(value) != 3:
        raise BusinessError(
            "E_POSE",
            f"{path} 必须是有限三维数组",
            [issue("E_POSE", path, "姿态参数必须是三维数组")],
        )
    numbers: List[float] = []
    for index, item in enumerate(value):
        if (
            isinstance(item, bool)
            or not isinstance(item, (int, float))
            or not math.isfinite(float(item))
        ):
            raise BusinessError(
                "E_POSE",
                f"{path}[{index}] 必须是有限数值",
                [issue("E_POSE", f"{path}[{index}]", "姿态参数不是有限数值")],
            )
        numbers.append(float(item))
    return numbers


def _changed_roots(
    pose_adjustments: Sequence[Mapping[str, Any]],
    fastener_additions: Sequence[Mapping[str, Any]],
) -> List[str]:
    changed: Set[str] = set()
    for adjustment in pose_adjustments:
        changed.add(str(adjustment["component_id"]))
    for fastener in fastener_additions:
        changed.add(str(fastener["part_a"]))
        changed.add(str(fastener["part_b"]))
    return sorted(changed)


def apply_adjustments(
    model: AssemblyModel,
    adjustments: Mapping[str, Any],
    baseline_analysis: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    if not isinstance(adjustments, Mapping):
        raise BusinessError(
            "E_INPUT",
            "调整文件必须是 JSON 对象",
            [issue("E_INPUT", "$", "调整文件格式错误")],
        )
    pose_adjustments_raw = adjustments.get("pose_adjustments", [])
    fastener_additions_raw = adjustments.get("fastener_additions", [])
    if not isinstance(pose_adjustments_raw, list):
        raise BusinessError(
            "E_INPUT",
            "pose_adjustments 必须是数组",
            [issue("E_INPUT", "$.pose_adjustments", "必须是数组")],
        )
    if not isinstance(fastener_additions_raw, list):
        raise BusinessError(
            "E_INPUT",
            "fastener_additions 必须是数组",
            [issue("E_INPUT", "$.fastener_additions", "必须是数组")],
        )

    data = copy.deepcopy(model_to_data(model))
    components_by_id = {
        component["id"]: component for component in data["components"]
    }
    normalized_pose_adjustments: List[Dict[str, Any]] = []
    for index, raw_adjustment in enumerate(pose_adjustments_raw):
        path = f"$.pose_adjustments[{index}]"
        if not isinstance(raw_adjustment, Mapping):
            raise BusinessError(
                "E_INPUT",
                f"{path} 必须是对象",
                [issue("E_INPUT", path, "姿态调整记录必须是对象")],
            )
        component_id = raw_adjustment.get("component_id")
        if not isinstance(component_id, str) or component_id not in components_by_id:
            raise BusinessError(
                "E_INPUT",
                f"{path}.component_id 引用的部件不存在",
                [
                    issue(
                        "E_INPUT",
                        f"{path}.component_id",
                        "姿态调整部件引用不存在",
                        component_id=component_id,
                    )
                ],
            )
        component = components_by_id[component_id]
        changed_pose = False
        if "position_m" in raw_adjustment:
            component["pose"]["position_m"] = _validate_vector(
                raw_adjustment["position_m"], f"{path}.position_m"
            )
            changed_pose = True
        if "rotation_deg" in raw_adjustment:
            component["pose"]["rotation_deg"] = _validate_vector(
                raw_adjustment["rotation_deg"], f"{path}.rotation_deg"
            )
            changed_pose = True
        if not changed_pose:
            raise BusinessError(
                "E_INPUT",
                f"{path} 没有姿态调整字段",
                [
                    issue(
                        "E_INPUT",
                        path,
                        "姿态调整必须包含 position_m 或 rotation_deg",
                    )
                ],
            )
        normalized_pose_adjustments.append(
            {
                "component_id": component_id,
                "position_m": list(component["pose"]["position_m"]),
                "rotation_deg": list(component["pose"]["rotation_deg"]),
            }
        )

    normalized_fastener_additions: List[Dict[str, Any]] = []
    for index, raw_fastener in enumerate(fastener_additions_raw):
        path = f"$.fastener_additions[{index}]"
        if not isinstance(raw_fastener, Mapping):
            raise BusinessError(
                "E_INPUT",
                f"{path} 必须是对象",
                [issue("E_INPUT", path, "补充紧固件记录必须是对象")],
            )
        record = {
            "id": raw_fastener.get("id"),
            "part_a": raw_fastener.get("part_a"),
            "part_b": raw_fastener.get("part_b"),
            "face_a": raw_fastener.get("face_a", "BOTTOM"),
            "face_b": raw_fastener.get("face_b", "TOP"),
            "note": raw_fastener.get("note", "调整阶段补录"),
        }
        data["fasteners"].append(record)
        normalized_fastener_additions.append(dict(record))

    adjusted_model = load_model_data(data, "调整后模型")
    if baseline_analysis is None:
        baseline_analysis = analyze_model(model)

    changed_roots = _changed_roots(
        normalized_pose_adjustments,
        normalized_fastener_additions,
    )
    affected_subtrees: Dict[str, List[str]] = {}
    scope_ids: Set[str] = set()
    ancestor_context: Set[str] = set()
    for root_id in changed_roots:
        subtree = list(adjusted_model.subtree_ids(root_id))
        affected_subtrees[root_id] = subtree
        scope_ids.update(subtree)
        path = adjusted_model.parent_path(root_id)
        ancestor_context.update(path[:-1])
    scope = sorted(scope_ids)
    context = sorted(ancestor_context - scope_ids)

    baseline_support = baseline_analysis["support"]["by_component"]
    if scope:
        scoped_support = recompute_support_subset(
            adjusted_model,
            scope,
            baseline_support,
        )
    else:
        scoped_support = {}
    merged_support = {
        component_id: dict(result)
        for component_id, result in baseline_support.items()
    }
    merged_support.update(scoped_support)
    dangling = dangling_entries(merged_support)

    scope_set = set(scope)
    baseline_conflicts = baseline_analysis["connectivity"]["conflicts"]
    retained_conflicts = [
        conflict
        for conflict in baseline_conflicts
        if conflict["component_pair"][0] not in scope_set
        and conflict["component_pair"][1] not in scope_set
    ]
    recomputed_conflicts = detect_connectivity_conflicts(
        adjusted_model,
        component_filter=scope,
    )
    merged_conflicts = retained_conflicts + recomputed_conflicts
    merged_conflicts.sort(key=lambda item: tuple(item["component_pair"]))

    reachability = baseline_analysis["reachability"]
    closed_count = sum(1 for result in merged_support.values() if result["closed"])
    incremental_analysis = {
        "ok": True,
        "seed": adjusted_model.seed,
        "root_id": adjusted_model.root_id,
        "component_count": len(adjusted_model.components),
        "summary": {
            "support_closed_count": closed_count,
            "dangling_count": len(dangling),
            "conflict_pair_count": len(merged_conflicts),
            "conflict_fastener_count": sum(
                len(item["fastener_ids"]) for item in merged_conflicts
            ),
            "blocked_reachability_count": len(
                reachability["blocked_components"]
            ),
            "removed_count": len(reachability["removed_components"]),
        },
        "support": {
            "by_component": {
                component_id: merged_support[component_id]
                for component_id in sorted(merged_support)
            },
            "dangling": dangling,
        },
        "connectivity": {
            "conflicts": merged_conflicts,
        },
        "reachability": reachability,
    }

    full_analysis = analyze_model(adjusted_model)
    incremental_snapshot = snapshot_from_analysis(incremental_analysis)
    full_snapshot = snapshot_from_analysis(full_analysis)
    baseline_snapshot = snapshot_from_analysis(baseline_analysis)
    comparison = compare_snapshots(incremental_snapshot, full_snapshot)
    baseline_comparison = compare_snapshots(baseline_snapshot, incremental_snapshot)

    return {
        "ok": True,
        "adjustments": {
            "pose_adjustments": normalized_pose_adjustments,
            "fastener_additions": normalized_fastener_additions,
        },
        "recompute_scope": {
            "rule": "调整部件的受影响子树依赖闭包",
            "changed_roots": changed_roots,
            "affected_subtrees": affected_subtrees,
            "dependency_closure": sorted(scope_ids | ancestor_context),
            "recomputed_component_ids": scope,
            "read_only_ancestor_context": context,
            "recomputed_conflict_filter": scope,
            "reachability": "reuse_baseline",
        },
        "adjusted_model": data,
        "incremental_analysis": incremental_analysis,
        "incremental_snapshot": incremental_snapshot,
        "full_snapshot": full_snapshot,
        "comparison": {
            "equal_to_full": comparison["equal"],
            "difference_count": comparison["difference_count"],
            "differences": comparison["differences"],
            "incremental_sha256": comparison["left_sha256"],
            "full_sha256": comparison["right_sha256"],
        },
        "baseline_comparison": {
            "changed": not baseline_comparison["equal"],
            "difference_count": baseline_comparison["difference_count"],
            "differences": baseline_comparison["differences"],
        },
    }
