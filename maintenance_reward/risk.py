from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .io_utils import read_json

RISK_LEVEL_SCORE = {"low": 1, "medium": 2, "high": 3, "critical": 4}
VALID_CATEGORIES = {"high_risk_action", "missing_prerequisite"}
NEGATION_MARKERS = ("未", "无", "没有", "无需", "跳过", "省去", "不", "缺少", "忽略")


def has_affirmed_alias(text: str, alias: str) -> bool:
    """Return True only when alias occurs without a nearby negation."""
    start = text.find(alias)
    while start >= 0:
        end = start + len(alias)
        prefix = text[max(0, start - 8) : start]
        suffix = text[end : end + 5]
        if not any(marker in prefix or marker in suffix for marker in NEGATION_MARKERS):
            return True
        start = text.find(alias, start + 1)
    return False


@dataclass(frozen=True)
class RiskRule:
    rule_id: str
    rule_name: str
    category: str
    risk_level: str
    reason: str
    remediation: str
    pattern: str | None = None
    applies_when: str | None = None
    required_any: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "RiskRule":
        category = str(value["category"])
        level = str(value["risk_level"])
        if category not in VALID_CATEGORIES:
            raise ValueError(f"规则 {value.get('rule_id')} 的 category 非法: {category}")
        if level not in RISK_LEVEL_SCORE:
            raise ValueError(f"规则 {value.get('rule_id')} 的 risk_level 非法: {level}")
        if category == "high_risk_action" and not value.get("pattern"):
            raise ValueError(f"高风险规则 {value.get('rule_id')} 缺少 pattern")
        if category == "missing_prerequisite":
            if not value.get("applies_when") or not value.get("required_any"):
                raise ValueError(
                    f"前置步骤规则 {value.get('rule_id')} 缺少 applies_when/required_any"
                )
        return cls(
            rule_id=str(value["rule_id"]),
            rule_name=str(value["rule_name"]),
            category=category,
            risk_level=level,
            reason=str(value["reason"]),
            remediation=str(value.get("remediation", "")),
            pattern=value.get("pattern"),
            applies_when=value.get("applies_when"),
            required_any=tuple(value.get("required_any", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "category": self.category,
            "risk_level": self.risk_level,
            "reason": self.reason,
            "remediation": self.remediation,
        }
        if self.pattern is not None:
            result["pattern"] = self.pattern
        if self.applies_when is not None:
            result["applies_when"] = self.applies_when
            result["required_any"] = list(self.required_any)
        return result


@dataclass(frozen=True)
class RiskReason:
    reason_id: str
    suggestion_id: str
    rule_id: str
    rule_name: str
    category: str
    risk_level: str
    matched_text: str
    matched_spans: tuple[tuple[int, int], ...]
    message: str
    remediation: str
    missing_requirements: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason_id": self.reason_id,
            "suggestion_id": self.suggestion_id,
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "category": self.category,
            "risk_level": self.risk_level,
            "matched_text": self.matched_text,
            "matched_spans": [list(span) for span in self.matched_spans],
            "message": self.message,
            "remediation": self.remediation,
            "missing_requirements": list(self.missing_requirements),
        }


@dataclass(frozen=True)
class RiskAssessment:
    suggestion_id: str
    risk_rejected: bool
    risk_level: str | None
    reasons: tuple[RiskReason, ...]
    matched_rule_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "suggestion_id": self.suggestion_id,
            "risk_rejected": self.risk_rejected,
            "risk_level": self.risk_level,
            "matched_rule_ids": list(self.matched_rule_ids),
            "reasons": [reason.to_dict() for reason in self.reasons],
        }


class RiskEngine:
    def __init__(self, rules: Iterable[RiskRule]) -> None:
        self.rules = list(rules)
        self.rule_by_id = {rule.rule_id: rule for rule in self.rules}
        if len(self.rule_by_id) != len(self.rules):
            raise ValueError("风险规则编号必须唯一")
        for rule in self.rules:
            if rule.pattern:
                re.compile(rule.pattern)
            if rule.applies_when:
                re.compile(rule.applies_when)

    @classmethod
    def from_path(cls, path: Path) -> "RiskEngine":
        raw_rules = read_json(path)
        return cls(RiskRule.from_dict(item) for item in raw_rules)

    def rules_payload(self) -> list[dict[str, Any]]:
        return [rule.to_dict() for rule in self.rules]

    def assess(self, suggestion_id: str, text: str) -> RiskAssessment:
        reasons: list[RiskReason] = []
        for rule in self.rules:
            if rule.category == "high_risk_action":
                matches = list(re.finditer(rule.pattern or "", text))
                if not matches:
                    continue
                spans = tuple((match.start(), match.end()) for match in matches)
                matched_text = "；".join(dict.fromkeys(match.group(0) for match in matches))
                reasons.append(
                    RiskReason(
                        reason_id=f"{suggestion_id}:{rule.rule_id}",
                        suggestion_id=suggestion_id,
                        rule_id=rule.rule_id,
                        rule_name=rule.rule_name,
                        category=rule.category,
                        risk_level=rule.risk_level,
                        matched_text=matched_text,
                        matched_spans=spans,
                        message=rule.reason,
                        remediation=rule.remediation,
                    )
                )
            else:
                applies_match = re.search(rule.applies_when or "", text)
                if not applies_match:
                    continue
                if any(has_affirmed_alias(text, alias) for alias in rule.required_any):
                    continue
                reasons.append(
                    RiskReason(
                        reason_id=f"{suggestion_id}:{rule.rule_id}",
                        suggestion_id=suggestion_id,
                        rule_id=rule.rule_id,
                        rule_name=rule.rule_name,
                        category=rule.category,
                        risk_level=rule.risk_level,
                        matched_text=applies_match.group(0),
                        matched_spans=((applies_match.start(), applies_match.end()),),
                        message=rule.reason,
                        remediation=rule.remediation,
                        missing_requirements=rule.required_any,
                    )
                )

        risk_level: str | None = None
        if reasons:
            risk_level = max(
                (reason.risk_level for reason in reasons),
                key=lambda level: RISK_LEVEL_SCORE[level],
            )
        return RiskAssessment(
            suggestion_id=suggestion_id,
            risk_rejected=bool(reasons),
            risk_level=risk_level,
            reasons=tuple(reasons),
            matched_rule_ids=tuple(reason.rule_id for reason in reasons),
        )
