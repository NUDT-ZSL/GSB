"""Per-request visibility and cross-team write boundary decisions."""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any, Iterable, Mapping, Optional

from .models import (
    Decision,
    NormalizedRequest,
    VisibilityRule,
    Violation,
    WhitelistRule,
)


def _rule_specificity(pattern: str, ordinal: int) -> tuple[int, int, int]:
    """Prefer exact patterns, then longer patterns, then earlier CSV rows."""

    has_wildcard = any(char in pattern for char in "*?[")
    return (1 if has_wildcard else 0, -len(pattern), ordinal)


def _choose_topic_rule(
    candidates: Iterable[Any],
) -> Optional[Any]:
    matched = list(candidates)
    if not matched:
        return None
    return sorted(
        matched,
        key=lambda rule: _rule_specificity(rule.topic_pattern, rule.ordinal),
    )[0]


class BoundaryPolicy:
    """Authoritative matrix/whitelist policy with no production-channel access."""

    def __init__(
        self,
        visibility_rules: Iterable[VisibilityRule],
        whitelist_rules: Iterable[WhitelistRule],
        channel_by_team: Mapping[str, str],
    ) -> None:
        self.visibility_rules = tuple(visibility_rules)
        self.whitelist_rules = tuple(whitelist_rules)
        self.channel_by_team = dict(channel_by_team)

    def _visibility_lookup(
        self, source_team: str, topic: str
    ) -> tuple[bool, str, str, bool]:
        candidates = [
            rule
            for rule in self.visibility_rules
            if rule.team == source_team and fnmatchcase(topic, rule.topic_pattern)
        ]
        chosen = _choose_topic_rule(candidates)
        if chosen is None:
            missing_id = f"MISSING:VISIBILITY:{source_team}:{topic}"
            return False, missing_id, "可见性矩阵缺项", True
        if chosen.allowed:
            return True, chosen.rule_id, "可见性矩阵允许", False
        return False, chosen.rule_id, "可见性矩阵条目拒绝", False

    def _write_lookup(
        self, source_team: str, target_team: str, topic: str
    ) -> tuple[bool, str, str, bool]:
        if source_team == target_team:
            return True, f"SAME-TEAM-WRITE:{source_team}", "同班组写入放行", False

        candidates = [
            rule
            for rule in self.whitelist_rules
            if rule.source_team == source_team
            and rule.target_team == target_team
            and fnmatchcase(topic, rule.topic_pattern)
        ]
        chosen = _choose_topic_rule(candidates)
        if chosen is None:
            missing_id = (
                f"MISSING:WRITE-WHITELIST:{source_team}:{target_team}:{topic}"
            )
            return False, missing_id, "跨班组写入白名单未覆盖", True
        if chosen.allowed:
            return True, chosen.rule_id, "跨班组写入白名单允许", False
        return False, chosen.rule_id, "跨班组写入白名单条目拒绝", False

    def decide(self, request: NormalizedRequest) -> Decision:
        subscription_admitted: Optional[bool] = None
        subscription_rule_id: Optional[str] = None
        subscription_reason = ""
        if request.wants_subscription:
            (
                subscription_admitted,
                subscription_rule_id,
                subscription_reason,
                subscription_missing,
            ) = self._visibility_lookup(request.source_team, request.topic)
        else:
            subscription_missing = False

        write_admitted: Optional[bool] = None
        write_rule_id: Optional[str] = None
        write_reason = ""
        if request.wants_write:
            (
                write_admitted,
                write_rule_id,
                write_reason,
                write_missing,
            ) = self._write_lookup(
                request.source_team, request.target_team, request.topic
            )
        else:
            write_missing = False

        missing_rules: list[str] = []
        if subscription_missing and subscription_rule_id:
            missing_rules.append(subscription_rule_id)
        if write_missing and write_rule_id:
            missing_rules.append(write_rule_id)

        target_channel = self.channel_by_team.get(request.target_team)
        if not target_channel:
            missing_rules.append(f"MISSING:CHANNEL:{request.target_team}")

        policy_admitted = (subscription_admitted is not False) and (
            write_admitted is not False
        )
        failure_codes: list[str] = []
        failure_reasons: list[str] = []
        if subscription_admitted is False:
            failure_codes.append("not_visible")
            failure_reasons.append(subscription_reason)
        if write_admitted is False:
            failure_codes.append("whitelist_not_covered")
            failure_reasons.append(write_reason)
        if not target_channel:
            failure_codes.append("channel_not_found")
            failure_reasons.append("目标影子通道不存在")

        admitted = policy_admitted and bool(target_channel)
        if admitted:
            reason_code = "admitted"
            reason = "边界裁决通过"
        elif failure_codes:
            reason_code = (
                failure_codes[0]
                if len(failure_codes) == 1
                else failure_codes[0] + "_and_" + "+".join(failure_codes[1:])
            )
            reason = "；".join(reason for reason in failure_reasons if reason)
        else:
            reason_code = "policy_rejected"
            reason = "边界裁决拒绝"

        return Decision(
            request_id=request.request_id,
            sequence=request.sequence,
            target_team=request.target_team,
            target_channel=target_channel,
            admitted=admitted,
            subscription_admitted=subscription_admitted,
            subscription_rule_id=subscription_rule_id,
            subscription_reason=subscription_reason,
            write_admitted=write_admitted,
            write_rule_id=write_rule_id,
            write_reason=write_reason,
            reason_code=reason_code,
            reason=reason,
            missing_rules=tuple(missing_rules),
            trace={
                "source_team": request.source_team,
                "target_team": request.target_team,
                "topic": request.topic,
                "matrix_missing": subscription_missing,
                "whitelist_missing": write_missing,
                "policy_admitted": policy_admitted,
            },
        )


def collect_violations(
    requests: Iterable[NormalizedRequest],
    decisions: Iterable[Decision],
) -> tuple[Violation, ...]:
    """Merge subscription and write interception evidence per request."""

    decision_index = {decision.request_id: decision for decision in decisions}
    violations: list[Violation] = []
    for request in requests:
        decision = decision_index[request.request_id]
        violation_types: list[str] = []
        rule_ids: list[str] = []
        reasons: list[str] = []

        if request.wants_subscription and decision.subscription_admitted is False:
            violation_types.append("subscription")
            if decision.subscription_rule_id:
                rule_ids.append(decision.subscription_rule_id)
            reasons.append(decision.subscription_reason)

        if request.wants_write and decision.write_admitted is False:
            violation_types.append("write")
            if decision.write_rule_id:
                rule_ids.append(decision.write_rule_id)
            reasons.append(decision.write_reason)

        if not violation_types:
            continue
        violations.append(
            Violation(
                request_id=request.request_id,
                sequence=request.sequence,
                source_team=request.source_team,
                target_team=request.target_team,
                topic=request.topic,
                request_time=request.request_time,
                violation_types=tuple(violation_types),
                boundary_rule_ids=tuple(rule_ids),
                reasons=tuple(reason for reason in reasons if reason),
                cross_team=request.source_team != request.target_team,
            )
        )
    return tuple(violations)
