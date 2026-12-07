"""被裁决变更清单与延后/拆分/改期建议（业务要求 5）。"""

from __future__ import annotations

import math
from typing import Any

from .conflicts import ConflictAnalysis
from .models import (
    ADVICE_ACTION_LABELS,
    CONFLICT_TYPE_LABELS,
    AdviceAction,
    AdviceItem,
    Change,
)


HIGH_DEGREE = 3


def conflict_targets(change_id: str, analysis: ConflictAnalysis) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    for neighbor in sorted(analysis.neighbors(change_id)):
        pair = analysis.pair_between(change_id, neighbor)
        if pair is None:
            continue
        targets.append({
            "change_id": neighbor,
            "pair_key": pair.pair_key,
            "conflict_types": list(pair.conflict_types),
            "primary_type": pair.primary_type,
                "primary_type_label": CONFLICT_TYPE_LABELS[pair.primary_type],
            "time_overlap": pair.time_overlap,
            "overlap_minutes": pair.overlap_minutes,
            "basis_fields": _basis_fields(pair.basis),
        })
    return targets


def _basis_fields(basis: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    if "upstream_downstream" in basis:
        fields.append("dependencies.json:dependencies[].downstream/upstream(传递闭包)")
    if "shared_resource" in basis:
        fields.append("changes.json:changes[].shared_resources + resources.json:resources[].resource_id/namespace")
    if "same_service" in basis:
        fields.append("changes.json:changes[].service_id + window.rules.same_service_mutex")
    return fields


def build_advice_items(
    changes_by_id: dict[str, Change],
    analysis: ConflictAnalysis,
    unplaced: dict[str, dict[str, Any]],
    window_minutes: int,
) -> list[AdviceItem]:
    """为每个无法入批的变更生成一条可追溯建议（逐条，不只给总数）。"""
    items: list[AdviceItem] = []
    for change_id in sorted(unplaced):
        info = unplaced[change_id]
        change = changes_by_id[change_id]
        degree = analysis.degrees.get(change_id, 0)
        targets = conflict_targets(change_id, analysis)
        reason_code = info.get("reason_code", "unplaced")
        basis_entries: list[dict[str, Any]] = []

        basis_entries.append({
            "kind": "conflict_degree",
            "degree": degree,
            "threshold_high": HIGH_DEGREE,
            "statement": f"该变更在同窗口冲突图中关联 {degree} 个冲突变更",
        })
        for target in targets:
            basis_entries.append({
                "kind": "conflict_object",
                "object_change_id": target["change_id"],
                "conflict_types": target["conflict_types"],
                "primary_type": target["primary_type"],
                "basis_fields": target["basis_fields"],
            })

        if reason_code == "duration_exceeds_window":
            duration = change.duration_minutes or 0
            chunks = max(2, math.ceil(duration / max(1, window_minutes)))
            basis_entries.append({
                "kind": "duration_capacity",
                "duration_minutes": duration,
                "window_minutes": window_minutes,
                "exceed_by_minutes": duration - window_minutes,
                "suggested_split_chunks": chunks,
                "statement": f"单个变更时长 {duration} 分钟超过窗口长度 {window_minutes} 分钟，"
                             f"任何单批容量都无法容纳，建议拆为至多 {chunks} 个子变更",
            })
            if degree >= HIGH_DEGREE:
                action = AdviceAction.DEFER.value
                alternatives = [AdviceAction.SPLIT.value, AdviceAction.RESCHEDULE.value]
                reason = (f"时长超窗且冲突度数={degree}（高耦合），本窗口无法安全编排，"
                          "建议整体延后至下一窗口；若必须本窗口完成，先按阶段拆分并逐条走冲突串行")
            else:
                action = AdviceAction.SPLIT.value
                alternatives = [AdviceAction.RESCHEDULE.value, AdviceAction.DEFER.value]
                reason = (f"时长 {duration} 分钟超过窗口 {window_minutes} 分钟，"
                          "建议按执行阶段拆分为多个时长不超过窗口的子变更后重新申报")
        elif reason_code == "precedence_cycle":
            cycle = info.get("cycle", [])
            basis_entries.append({
                "kind": "precedence_cycle",
                "cycle_path": cycle,
                "statement": "变更间依赖/显式先后声明形成环，不存在满足全部前驱先行的批次次序",
            })
            if degree >= HIGH_DEGREE:
                action = AdviceAction.DEFER.value
                alternatives = [AdviceAction.RESCHEDULE.value, AdviceAction.SPLIT.value]
                reason = (f"偏序成环且冲突度数={degree}，建议延后窗口并先消解循环依赖"
                          "（修正依赖登记表或 order_after 声明）后重新裁决")
            else:
                action = AdviceAction.RESCHEDULE.value
                alternatives = [AdviceAction.DEFER.value]
                reason = "依赖/先后关系成环，建议改期并修正互为前置的申报，使偏序成为 DAG"
        else:
            action = AdviceAction.RESCHEDULE.value
            alternatives = [AdviceAction.DEFER.value]
            reason = info.get("reason", "约束不满足，无法排入任何批次")
            basis_entries.append({"kind": "general", "statement": reason})

        items.append(AdviceItem(
            change_id=change_id,
            action=action,
            action_label=ADVICE_ACTION_LABELS[action],
            conflict_degree=degree,
            reason_code=reason_code,
            reason=reason,
            targets=targets,
            basis_entries=basis_entries,
            alternative_actions=alternatives,
        ))
    return items


def build_adjudicated_rows(
    changes: list[Change],
    batch_index_by_change: dict[str, int],
    intra_position_by_change: dict[str, int],
    advice_by_change: dict[str, AdviceItem],
) -> list[dict[str, Any]]:
    """逐变更裁决清单：每个有效变更一行，含批次归属/位置或建议动作。"""
    rows: list[dict[str, Any]] = []
    for change in sorted(changes, key=lambda c: c.change_id):
        advice = advice_by_change.get(change.change_id)
        if advice is not None:
            rows.append({
                "change_id": change.change_id,
                "team": change.team,
                "service_id": change.service_id,
                "change_type": change.change_type,
                "verdict": "unscheduled",
                "batch_index": None,
                "intra_position": None,
                "recommended_action": advice.action,
                "recommended_action_label": advice.action_label,
                "reason_code": advice.reason_code,
                "conflict_degree": advice.conflict_degree,
                "advice_basis": advice.basis_entries,
            })
        else:
            rows.append({
                "change_id": change.change_id,
                "team": change.team,
                "service_id": change.service_id,
                "change_type": change.change_type,
                "verdict": "scheduled",
                "batch_index": batch_index_by_change.get(change.change_id),
                "intra_position": intra_position_by_change.get(change.change_id),
                "recommended_action": None,
                "recommended_action_label": None,
                "reason_code": None,
                "conflict_degree": None,
                "advice_basis": [],
            })
    return rows
