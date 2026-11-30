from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from .extractor import extract_work_order
from .models import (
    STATE_DEFECT,
    STATE_RECHECK,
    STATE_REPAIR,
    TimelineEvent,
    TimeConflict,
    TransitionCheck,
    Warning,
    WorkOrder,
)
from .parser import load_work_orders
from .rules import RuleTable, TransitionRule


def _wheel_slug(wheel_id: str) -> str:
    return wheel_id.replace("-", "")


class AuditEngine:
    def __init__(self, rule_table: RuleTable):
        self.rule_table = rule_table

    def audit(self, work_orders: Iterable[WorkOrder]) -> dict:
        extractions = [extract_work_order(work_order) for work_order in work_orders]
        events_by_wheel: dict[str, list[TimelineEvent]] = defaultdict(list)
        unrecognized_by_wheel: dict[str, list[dict]] = defaultdict(list)
        global_unrecognized: list[dict] = []
        for extraction_rank, extraction in enumerate(extractions, start=1):
            work_order = extraction.work_order
            for defect in extraction.defects:
                if defect.wheel_id is None:
                    continue
                event = TimelineEvent(
                    event_id=defect.event_id,
                    work_order_id=work_order.work_order_id,
                    wheel_id=defect.wheel_id,
                    state=STATE_DEFECT,
                    kind="defect",
                    description=defect.defect_type,
                    evidence=defect.evidence,
                    evidence_start=defect.evidence_start,
                    evidence_end=defect.evidence_end,
                    source_index=extraction_rank * 1_000_000
                    + (defect.time.sequence if defect.time else 0),
                    time=defect.time,
                    details={
                        "defect_type": defect.defect_type,
                        "axle": defect.axle,
                        "axle_normalized": defect.axle_normalized,
                        "dimensions_mm": defect.dimensions_mm,
                        "level": defect.level,
                    },
                )
                events_by_wheel[defect.wheel_id].append(event)

            for action in extraction.actions:
                if action.wheel_id is None:
                    continue
                event = TimelineEvent(
                    event_id=action.event_id,
                    work_order_id=work_order.work_order_id,
                    wheel_id=action.wheel_id,
                    state=action.state,
                    kind=action.kind,
                    description=action.action,
                    evidence=action.evidence,
                    evidence_start=action.evidence_start,
                    evidence_end=action.evidence_end,
                    source_index=extraction_rank * 1_000_000
                    + (action.time.sequence if action.time else 0),
                    time=action.time,
                    details={"action": action.action, **action.detail},
                )
                events_by_wheel[action.wheel_id].append(event)

            for item in extraction.unrecognized:
                payload = item.to_dict()
                if item.wheel_id:
                    unrecognized_by_wheel[item.wheel_id].append(payload)
                else:
                    global_unrecognized.append(payload)

        conflicts_by_wheel: dict[str, list[TimeConflict]] = defaultdict(list)

        for wheel_id, events in events_by_wheel.items():
            conflicts = self._detect_time_conflicts(wheel_id, events)
            conflicts_by_wheel[wheel_id].extend(conflicts)

        wheels: dict[str, dict] = {}
        for wheel_id in sorted(events_by_wheel):
            timeline = sorted(events_by_wheel[wheel_id], key=lambda event: event.sort_key)
            for sequence, event in enumerate(timeline, start=1):
                event.time.sequence = sequence

            conflicts = self._deduplicate_conflicts(conflicts_by_wheel.get(wheel_id, []))
            checks, warnings = self._check_transitions(wheel_id, timeline)
            summary = self._build_summary(
                wheel_id,
                timeline,
                warnings,
                conflicts,
                unrecognized_by_wheel.get(wheel_id, []),
            )
            wheels[wheel_id] = {
                "wheel_id": wheel_id,
                "summary": summary,
                "timeline": [event.to_dict() for event in timeline],
                "transitions": [check.to_dict() for check in checks],
                "warnings": [warning.to_dict() for warning in warnings],
                "conflicts": [conflict.to_dict() for conflict in conflicts],
                "unrecognized": unrecognized_by_wheel.get(wheel_id, []),
            }

        unresolved_wheels = sorted(set(unrecognized_by_wheel) - set(wheels))
        for wheel_id in unresolved_wheels:
            wheels[wheel_id] = {
                "wheel_id": wheel_id,
                "summary": self._build_unresolved_summary(
                    wheel_id, unrecognized_by_wheel[wheel_id]
                ),
                "timeline": [],
                "transitions": [],
                "warnings": [],
                "conflicts": [],
                "unrecognized": unrecognized_by_wheel[wheel_id],
            }

        warning_count = sum(len(wheel["warnings"]) for wheel in wheels.values())
        conflict_count = sum(len(wheel["conflicts"]) for wheel in wheels.values())
        unrecognized_count = len(global_unrecognized) + sum(
            len(wheel["unrecognized"]) for wheel in wheels.values()
        )
        noncompliant = sum(
            1
            for wheel in wheels.values()
            if wheel["summary"]["conclusion"] == "不合规"
        )
        risky = sum(
            1
            for wheel in wheels.values()
            if wheel["summary"]["conclusion"] == "存在风险"
        )
        return {
            "schema_version": "1.0",
            "rule_table": self.rule_table.to_dict(),
            "work_orders": [extraction.to_dict() for extraction in extractions],
            "wheels": [wheels[wheel_id] for wheel_id in sorted(wheels)],
            "global_unrecognized": global_unrecognized,
            "overview": {
                "work_order_count": len(extractions),
                "wheel_count": len(wheels),
                "defect_event_count": sum(
                    len(extraction.defects) for extraction in extractions
                ),
                "warning_count": warning_count,
                "conflict_count": conflict_count,
                "unrecognized_count": unrecognized_count,
                "noncompliant_wheel_count": noncompliant,
                "risk_wheel_count": risky,
                "compliant_wheel_count": sum(
                    1
                    for wheel in wheels.values()
                    if wheel["summary"]["conclusion"] == "合规"
                ),
            },
        }

    @staticmethod
    def _deduplicate_conflicts(conflicts: list[TimeConflict]) -> list[TimeConflict]:
        unique: dict[tuple[str, str, str], TimeConflict] = {}
        for conflict in conflicts:
            key = (conflict.conflict_type, conflict.message, conflict.evidence)
            unique.setdefault(key, conflict)
        return list(unique.values())

    @staticmethod
    def _detect_time_conflicts(
        wheel_id: str, events: list[TimelineEvent]
    ) -> list[TimeConflict]:
        conflicts: list[TimeConflict] = []
        by_work_order: dict[str, list[TimelineEvent]] = defaultdict(list)
        for event in events:
            by_work_order[event.work_order_id].append(event)

        for work_order_id, work_events in by_work_order.items():
            source_ordered = sorted(
                work_events,
                key=lambda event: (event.source_index, event.time.sequence),
            )
            previous = None
            for event in source_ordered:
                if event.time.date_value is None:
                    continue
                if (
                    previous is not None
                    and previous.time.date_value is not None
                    and event.time.date_value < previous.time.date_value
                ):
                    conflicts.append(
                        TimeConflict(
                            wheel_id=wheel_id,
                            work_order_id=work_order_id,
                            conflict_type="time_reversal",
                            message=(
                                f"叙述顺序中时间从 {previous.time.iso_date} 倒退到 "
                                f"{event.time.iso_date}，时间线次序不可靠"
                            ),
                            evidence=event.evidence,
                            evidence_start=event.evidence_start,
                            evidence_end=event.evidence_end,
                        )
                    )
                previous = event

        exact_times: dict[tuple[str, int], list[TimelineEvent]] = defaultdict(list)
        for event in events:
            if event.time.date_value is None:
                continue
            exact_times[(event.time.iso_date or "", event.time.sequence)].append(event)
        for (date_text, sequence), same_time_events in exact_times.items():
            work_orders = {event.work_order_id for event in same_time_events}
            states = {event.state for event in same_time_events}
            if len(work_orders) > 1:
                representative = sorted(
                    same_time_events,
                    key=lambda event: event.source_index,
                )[0]
                conflicts.append(
                    TimeConflict(
                        wheel_id=wheel_id,
                        work_order_id=representative.work_order_id,
                        conflict_type="time_overlap",
                        message=(
                            f"{date_text} 的同一时间节点（序号 {sequence}）来自多个工单，"
                            f"涉及状态：{'、'.join(sorted(states))}，需人工确认"
                        ),
                        evidence=representative.evidence,
                        evidence_start=representative.evidence_start,
                        evidence_end=representative.evidence_end,
                    )
                )
        return conflicts

    def _check_transitions(
        self, wheel_id: str, timeline: list[TimelineEvent]
    ) -> tuple[list[TransitionCheck], list[Warning]]:
        checks: list[TransitionCheck] = []
        warnings: list[Warning] = []
        seen_rule: set[str] = set()

        for index, (source_event, target_event) in enumerate(
            zip(timeline, timeline[1:])
        ):
            source_state = source_event.state
            target_state = target_event.state
            if source_event.time.date_value is None or target_event.time.date_value is None:
                continue
            if source_state == target_state:
                checks.append(
                    TransitionCheck(
                        wheel_id=wheel_id,
                        source_event=source_event,
                        target_event=target_event,
                        compliant=True,
                        rule_id=None,
                        rule_line=None,
                        allowed=True,
                        reason="相邻事件状态相同，不构成状态转移",
                    )
                )
                continue
            matching = self.rule_table.matching(source_state, target_state)
            between: list[str] = []
            check, rule, violation_type, missing = self._evaluate_transition(
                wheel_id,
                source_event,
                target_event,
                matching,
                between,
            )
            checks.append(check)
            if check.compliant:
                continue

            dedupe_key = check.rule_id or f"UNCOVERED:{source_state}->{target_state}"
            if dedupe_key in seen_rule:
                continue
            seen_rule.add(dedupe_key)

            warning_id = f"W-{_wheel_slug(wheel_id)}-{len(warnings) + 1:03d}"
            if rule is None:
                message = (
                    f"轮对 {wheel_id} 的状态转移 {source_state} -> {target_state} "
                    "未被规则表覆盖"
                )
            elif not rule.allowed:
                message = (
                    f"轮对 {wheel_id} 发生非法状态转移 {source_state} -> {target_state}；"
                    f"违反规则 {rule.rule_id}：{rule.describe()}"
                )
            else:
                message = (
                    f"轮对 {wheel_id} 的状态转移 {source_state} -> {target_state} "
                    f"缺少条件要求的中间状态：{'、'.join(missing)}；"
                    f"违反规则 {rule.rule_id}：{rule.describe()}"
                )
            warnings.append(
                Warning(
                    warning_id=warning_id,
                    wheel_id=wheel_id,
                    work_order_id=target_event.work_order_id,
                    rule_id=check.rule_id or f"UNCOVERED:{source_state}->{target_state}",
                    rule_line=check.rule_line,
                    source_state=source_state,
                    target_state=target_state,
                    warning_type=violation_type,
                    message=message,
                    evidence=target_event.evidence,
                    source_evidence=source_event.evidence,
                    missing_states=missing,
                    source_event_id=source_event.event_id,
                    target_event_id=target_event.event_id,
                )
            )
        return checks, warnings

    @staticmethod
    def _evaluate_transition(
        wheel_id: str,
        source_event: TimelineEvent,
        target_event: TimelineEvent,
        rules: list[TransitionRule],
        intermediate_states: list[str],
    ) -> tuple[TransitionCheck, TransitionRule | None, str, list[str]]:
        if not rules:
            check = TransitionCheck(
                wheel_id=wheel_id,
                source_event=source_event,
                target_event=target_event,
                compliant=False,
                rule_id=None,
                rule_line=None,
                allowed=None,
                reason="规则表未覆盖该状态转移",
            )
            return check, None, "uncovered_transition", []

        forbidden = [rule for rule in rules if not rule.allowed]
        conditional_allowed = [rule for rule in rules if rule.allowed]
        met_allowed = [
            rule
            for rule in conditional_allowed
            if rule.condition_met(intermediate_states)
        ]
        if met_allowed and not forbidden:
            rule = met_allowed[0]
            check = TransitionCheck(
                wheel_id=wheel_id,
                source_event=source_event,
                target_event=target_event,
                compliant=True,
                rule_id=rule.rule_id,
                rule_line=rule.line_number,
                allowed=rule.allowed,
            )
            return check, rule, "", []

        if forbidden:
            rule = forbidden[0]
            check = TransitionCheck(
                wheel_id=wheel_id,
                source_event=source_event,
                target_event=target_event,
                compliant=False,
                rule_id=rule.rule_id,
                rule_line=rule.line_number,
                allowed=rule.allowed,
                reason="规则明确禁止该状态转移",
                missing_states=list(rule.required_states),
            )
            return check, rule, "illegal_transition", list(rule.required_states)

        rule = conditional_allowed[0]
        missing = [
            state for state in rule.required_states if state not in intermediate_states
        ]
        check = TransitionCheck(
            wheel_id=wheel_id,
            source_event=source_event,
            target_event=target_event,
            compliant=False,
            rule_id=rule.rule_id,
            rule_line=rule.line_number,
            allowed=rule.allowed,
            reason="规则允许该转移，但条件说明要求的中间状态缺失",
            missing_states=missing,
        )
        return check, rule, "missing_required_stage", missing

    def _build_summary(
        self,
        wheel_id: str,
        timeline: list[TimelineEvent],
        warnings: list[Warning],
        conflicts: list[TimeConflict],
        unrecognized: list[dict],
    ) -> dict:
        defect_events = [event for event in timeline if event.kind == "defect"]
        distribution = Counter(
            event.details.get("defect_type", event.description)
            for event in defect_events
        )
        levels = [
            event.details.get("level")
            for event in defect_events
            if event.details.get("level") is not None
        ]
        unknown_time_events = [
            event for event in timeline if event.time.date_value is None
        ]
        illegal_warnings = [
            warning
            for warning in warnings
            if warning.warning_type in {"illegal_transition", "missing_required_stage"}
        ]
        risky_warnings = [
            warning
            for warning in warnings
            if warning.warning_type == "uncovered_transition"
        ]
        final_state = timeline[-1].state if timeline else None
        open_states = {STATE_DEFECT, STATE_REPAIR, STATE_RECHECK}

        if illegal_warnings:
            conclusion = "不合规"
        elif (
            conflicts
            or unrecognized
            or unknown_time_events
            or risky_warnings
            or final_state in open_states
        ):
            conclusion = "存在风险"
        else:
            conclusion = "合规"

        basis: list[dict] = []
        for warning in illegal_warnings:
            basis.append(
                {
                    "kind": "warning",
                    "reference": warning.warning_id,
                    "rule_id": warning.rule_id,
                    "states": [warning.source_state, warning.target_state],
                    "missing_states": warning.missing_states,
                    "evidence": warning.evidence,
                }
            )
        for warning in risky_warnings:
            basis.append(
                {
                    "kind": "warning",
                    "reference": warning.warning_id,
                    "rule_id": warning.rule_id,
                    "states": [warning.source_state, warning.target_state],
                    "evidence": warning.evidence,
                }
            )
        for conflict in conflicts:
            basis.append(
                {
                    "kind": "time_conflict",
                    "reference": conflict.conflict_type,
                    "message": conflict.message,
                    "evidence": conflict.evidence,
                }
            )
        for event in unknown_time_events:
            basis.append(
                {
                    "kind": "unknown_time",
                    "reference": event.event_id,
                    "message": event.time.reason,
                    "evidence": event.evidence,
                }
            )
        for item in unrecognized:
            basis.append(
                {
                    "kind": "unrecognized",
                    "reference": item["work_order_id"],
                    "message": item["reason"],
                    "evidence": item["evidence"],
                }
            )
        if final_state in open_states:
            basis.append(
                {
                    "kind": "open_timeline",
                    "reference": timeline[-1].event_id,
                    "message": f"时间线结束于“{final_state}”，未见闭环记录",
                    "evidence": timeline[-1].evidence,
                }
            )

        if conclusion == "合规":
            sentence = (
                f"轮对 {wheel_id} 审核合规：{len(defect_events)} 个缺陷事件，"
                f"{len(timeline)} 个状态节点，无非法转移。"
            )
        elif conclusion == "不合规":
            sentence = (
                f"轮对 {wheel_id} 审核不合规：{len(illegal_warnings)} 条非法转移/"
                "缺失环节告警，详见 "
                + "、".join(warning.warning_id for warning in illegal_warnings)
                + "。"
            )
        else:
            reasons = []
            if conflicts:
                reasons.append(f"{len(conflicts)} 处时间冲突")
            if unrecognized:
                reasons.append(f"{len(unrecognized)} 个未识别项")
            if unknown_time_events:
                reasons.append(f"{len(unknown_time_events)} 个时间未知事件")
            if risky_warnings:
                reasons.append(f"{len(risky_warnings)} 条规则未覆盖告警")
            if final_state in open_states:
                reasons.append(f"时间线结束于“{final_state}”")
            sentence = f"轮对 {wheel_id} 存在风险：" + "；".join(reasons) + "。"

        return {
            "wheel_id": wheel_id,
            "defect_event_count": len(defect_events),
            "defect_type_distribution": dict(sorted(distribution.items())),
            "timeline_length": len(timeline),
            "warning_count": len(warnings),
            "conflict_count": len(conflicts),
            "unrecognized_count": len(unrecognized),
            "unknown_time_count": len(unknown_time_events),
            "max_defect_level": max(levels) if levels else None,
            "final_state": final_state,
            "conclusion": conclusion,
            "conclusion_sentence": sentence,
            "conclusion_basis": basis,
        }

    @staticmethod
    def _build_unresolved_summary(
        wheel_id: str, unrecognized: list[dict]
    ) -> dict:
        return {
            "wheel_id": wheel_id,
            "defect_event_count": 0,
            "defect_type_distribution": {},
            "timeline_length": 0,
            "warning_count": 0,
            "conflict_count": 0,
            "unrecognized_count": len(unrecognized),
            "unknown_time_count": 0,
            "max_defect_level": None,
            "final_state": None,
            "conclusion": "存在风险",
            "conclusion_sentence": (
                f"轮对 {wheel_id} 存在风险：{len(unrecognized)} 个缺陷描述未能完整抽取，"
                "未形成有效时间线。"
            ),
            "conclusion_basis": [
                {
                    "kind": "unrecognized",
                    "reference": item["work_order_id"],
                    "message": item["reason"],
                    "evidence": item["evidence"],
                }
                for item in unrecognized
            ],
        }


def audit_directory(
    work_order_dir: str | Path,
    rule_table: RuleTable,
) -> dict:
    work_orders = load_work_orders(work_order_dir)
    return AuditEngine(rule_table).audit(work_orders)
