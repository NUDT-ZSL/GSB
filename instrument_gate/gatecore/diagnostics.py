"""Read-only explanation view for gate decisions."""

from __future__ import annotations

from typing import Any

from .timeline import NOT_READY, READY, UNKNOWN


def _expected_reason_from_sources(decision: dict[str, Any]) -> tuple[str, str | None]:
    required = [dep for dep in decision["dependencies"] if dep["required"]]
    first_not_ready = next(
        (dep for dep in required if dep["effective_status"] == NOT_READY), None
    )
    if first_not_ready is not None:
        return "DEPENDENCY_NOT_READY", first_not_ready["dep_id"]
    first_unknown = next(
        (dep for dep in required if dep["effective_status"] == UNKNOWN), None
    )
    if first_unknown is not None:
        return "INSUFFICIENT_EVIDENCE", first_unknown["dep_id"]
    return "READY", None


def _dependency_explanation(dep: dict[str, Any]) -> dict[str, Any]:
    source = dep.get("observation_source", {})
    inference = dep.get("inference")
    return {
        "dep_id": dep["dep_id"],
        "dep_kind": dep["dep_kind"],
        "required": dep["required"],
        "endpoint_id": dep.get("endpoint_id"),
        "depends_on_task_id": dep.get("depends_on_task_id"),
        "observed_status": dep["observed_status"],
        "effective_status": dep["effective_status"],
        "confidence": dep["confidence"],
        "observation_source": {
            "kind": source.get("kind"),
            "instrument_id": source.get("instrument_id"),
            "endpoint_id": source.get("endpoint_id"),
            "expected_tick_count": source.get("expected_tick_count"),
            "visible_winner_record_count": source.get("visible_winner_record_count"),
            "visible_winner_record_ids": source.get("visible_winner_record_ids"),
            "visible_upload_ids": source.get("visible_upload_ids"),
            "covered_record_count": source.get("covered_record_count"),
            "covered_records": source.get("covered_records"),
            "slot_status_counts": source.get("slot_status_counts"),
            "evaluation_ms": source.get("evaluation_ms"),
            "horizon_ms": source.get("horizon_ms"),
        },
        "inference": inference,
        "missing_intervals": dep.get("missing_intervals"),
    }


def check_source_consistency(decision: dict[str, Any]) -> dict[str, Any]:
    expected_reason, expected_first = _expected_reason_from_sources(decision)
    recorded_reason = decision.get("reason_code")
    first_blocking = decision.get("first_blocking_dependency") or {}
    actual_first = first_blocking.get("dep_id")
    checks = []
    if recorded_reason != expected_reason:
        checks.append(
            {
                "code": "REASON_CODE_DOES_NOT_MATCH_DEPENDENCY_SOURCES",
                "recorded": recorded_reason,
                "expected_from_sources": expected_reason,
            }
        )
    if expected_first is not None and actual_first != expected_first:
        checks.append(
            {
                "code": "FIRST_BLOCKING_DEPENDENCY_DOES_NOT_MATCH",
                "recorded": actual_first,
                "expected_from_sources": expected_first,
            }
        )
    if decision.get("result") == "ALLOWED" and expected_reason != READY:
        checks.append(
            {
                "code": "ALLOWED_DESPITE_NON_READY_SOURCE_DETAILS",
                "expected_from_sources": expected_reason,
            }
        )
    if checks:
        return {
            "status": "POSSIBLE_GATE_RULE_MISMATCH",
            "message": (
                "拦截/放行原因码与依赖来源明细不一致；可能是门禁规则或配置问题。"
                "诊断视图只提示，不覆盖已持久化的裁决结果。"
            ),
            "checks": checks,
            "recorded_decision_unchanged": True,
        }
    return {
        "status": "CONSISTENT",
        "message": "原因码、首个阻塞依赖与依赖来源明细一致。",
        "checks": [],
        "recorded_decision_unchanged": True,
    }


def explain_decision(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision": {
            "decision_id": decision["decision_id"],
            "task_id": decision["task_id"],
            "revision": decision["revision"],
            "result": decision["result"],
            "reason_code": decision["reason_code"],
            "reason_text": decision["reason_text"],
            "admission_ms": decision["admission_ms"],
            "deadline_ms": decision["deadline_ms"],
            "decided_at_ms": decision["decided_at_ms"],
            "wait_time_ms": decision["wait_time_ms"],
        },
        "first_blocking_dependency": decision.get("first_blocking_dependency"),
        "dependencies": [
            _dependency_explanation(dep) for dep in decision["dependencies"]
        ],
        "comparison_with_previous": decision.get("comparison"),
        "configuration_check": check_source_consistency(decision),
    }


def render_text(view: dict[str, Any]) -> str:
    decision = view["decision"]
    lines = [
        f"任务: {decision['task_id']}  裁决: {decision['result']}  原因: {decision['reason_code']}",
        f"决策编号: {decision['decision_id']}",
        f"受理={decision['admission_ms']}ms  截止={decision['deadline_ms']}ms  "
        f"裁决时刻={decision['decided_at_ms']}ms  等待={decision['wait_time_ms']}ms",
        decision["reason_text"],
        "依赖明细:",
    ]
    for dep in view["dependencies"]:
        source = dep["observation_source"]
        inference = dep["inference"]
        lines.append(
            f"- {dep['dep_id']}: 观测={dep['observed_status']} "
            f"有效={dep['effective_status']} 置信度={dep['confidence']} "
            f"来源={source.get('kind')}"
        )
        if dep.get("endpoint_id"):
            lines.append(
                f"  端点={dep['endpoint_id']} 期望槽位={source.get('expected_tick_count')} "
                f"胜出记录={source.get('visible_winner_record_count')} "
                f"覆盖记录={source.get('covered_record_count')}"
            )
        if inference:
            lines.append(
                f"  推断={inference.get('mode')}/{inference.get('support_type')} "
                f"值={inference.get('inferred_status')} "
                f"置信度={inference.get('confidence')} "
                f"关系={inference.get('relation_id')} "
                f"替代端点={inference.get('source_endpoint_id')}"
            )
    comparison = view.get("comparison_with_previous")
    if comparison:
        lines.append(
            f"重入比对: {comparison.get('status')} "
            f"结论变化={comparison.get('conclusion_changed')} "
            f"来源变化={comparison.get('source_changed')} "
            f"变化项={len(comparison.get('changes', []))}"
        )
    check = view["configuration_check"]
    lines.append(f"一致性检查: {check['status']} - {check['message']}")
    for item in check.get("checks", []):
        lines.append(f"  警告: {item['code']} {item}")
    return "\n".join(lines)
