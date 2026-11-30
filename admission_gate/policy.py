from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import PolicyError
from .loader import load_structured_file
from .util import sha256_json


DEFAULT_LEVELS = {
    "compatible": 0,
    "info": 0,
    "warning": 1,
    "breaking": 2,
    "critical": 3,
}

DEFAULT_CHANGE_LEVELS: dict[str, Any] = {
    "type_widened": "compatible",
    "type_narrowed": "breaking",
    "type_changed": "breaking",
    "field_renamed": "breaking",
    "enum_added": "compatible",
    "enum_removed": "breaking",
    "enum_restriction_removed": "compatible",
    "enum_restriction_added": "breaking",
    "required_added": {"request": "breaking", "response": "compatible"},
    "required_removed": {"request": "compatible", "response": "breaking"},
    "default_changed": "warning",
    "nullable_added": {"request": "compatible", "response": "breaking"},
    "nullable_removed": {"request": "breaking", "response": "compatible"},
    "operation_missing": "breaking",
    "response_missing": "breaking",
    "field_missing": "breaking",
    "provider_field_added": "compatible",
    "contract_test_failure": "breaking",
}

DEFAULT_CHANGE_PRIORITIES = {
    "type_changed": 100,
    "field_renamed": 99,
    "type_narrowed": 95,
    "enum_removed": 90,
    "enum_restriction_added": 85,
    "required_added": 80,
    "required_removed": 75,
    "nullable_removed": 70,
    "nullable_added": 65,
    "field_missing": 60,
    "operation_missing": 58,
    "response_missing": 56,
    "contract_test_failure": 55,
    "default_changed": 50,
    "enum_added": 40,
    "enum_restriction_removed": 35,
    "type_widened": 30,
    "provider_field_added": 10,
}

DECISION_ALIASES = {
    "block": "block",
    "blocked": "block",
    "deny": "block",
    "fail": "block",
    "warn": "warn",
    "warning": "warn",
    "exempt": "exempt",
    "waive": "exempt",
    "waived": "exempt",
    "allow": "allow",
    "pass": "allow",
    "passed": "allow",
}


@dataclass(frozen=True)
class PolicyDecision:
    decision: str
    reason_code: str
    default_applied: bool
    rule_index: int | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "default_applied": self.default_applied,
            "message": self.message,
            "reason_code": self.reason_code,
            "rule_index": self.rule_index,
        }


class CompatibilityPolicy:
    def __init__(self, data: dict[str, Any], source: str = "policy"):
        if not isinstance(data, dict):
            raise PolicyError("policy document must be an object")
        self.data = data
        self.source = source
        self.policy_version = str(data.get("policy_version", data.get("version", "1")))

        raw_levels = data.get("levels", DEFAULT_LEVELS)
        if not isinstance(raw_levels, dict) or not raw_levels:
            raise PolicyError("policy.levels must be a non-empty object", "/levels")
        self.levels: dict[str, int] = {}
        for name, value in raw_levels.items():
            if isinstance(value, dict):
                value = value.get("severity")
            if not isinstance(value, int):
                raise PolicyError(
                    f"level {name!r} must have an integer severity",
                    f"/levels/{name}",
                )
            self.levels[str(name).lower()] = value

        allowed = data.get(
            "allowed_types",
            ["string", "integer", "number", "boolean", "object", "array", "null"],
        )
        if not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed):
            raise PolicyError("policy.allowed_types must be a list of strings", "/allowed_types")
        self.allowed_types = tuple(sorted(set(allowed)))

        raw_change_levels = data.get("change_levels", {})
        if not isinstance(raw_change_levels, dict):
            raise PolicyError("policy.change_levels must be an object", "/change_levels")
        self.change_levels = dict(DEFAULT_CHANGE_LEVELS)
        self.change_levels.update(raw_change_levels)

        raw_priorities = data.get(
            "change_priorities",
            data.get("merge_priorities", {}),
        )
        if not isinstance(raw_priorities, dict):
            raise PolicyError(
                "policy.change_priorities must be an object",
                "/change_priorities",
            )
        self.change_priorities = dict(DEFAULT_CHANGE_PRIORITIES)
        for key, value in raw_priorities.items():
            if not isinstance(value, int):
                raise PolicyError(
                    f"change priority {key!r} must be an integer",
                    f"/change_priorities/{key}",
                )
            self.change_priorities[str(key)] = value

        self.default_decision = self._normalize_decision(
            data.get("default_decision", data.get("default_action", "block")),
            "/default_decision",
        )
        self.default_reason_code = str(
            data.get("default_reason_code", "NO_MATCHING_POLICY_RULE")
        )
        self.default_message = str(
            data.get(
                "default_message",
                "no policy rule matched the consumer tier and compatibility level; "
                "the default blocking rule was applied",
            )
        )
        self.rules = self._parse_rules(data.get("rules", []))
        self.digest = sha256_json(data)

    @classmethod
    def load(cls, path: Path) -> "CompatibilityPolicy":
        data = load_structured_file(path)
        return cls(data, source=path.as_posix())

    def severity(self, level: str) -> int:
        normalized = level.lower()
        if normalized in self.levels:
            return self.levels[normalized]
        if normalized in {"compatible", "info"}:
            return 0
        return self.levels.get("breaking", 2)

    def has_level(self, level: str) -> bool:
        return level.lower() in self.levels

    def level_for_issue(self, issue_type: str, location: str) -> str:
        raw = self.change_levels.get(issue_type, "breaking")
        if isinstance(raw, str):
            return raw.lower()
        if isinstance(raw, dict):
            for key in self._location_selectors(location):
                if key in raw and isinstance(raw[key], str):
                    return raw[key].lower()
            if "default" in raw and isinstance(raw["default"], str):
                return raw["default"].lower()
        return "breaking"

    def priority_for_issue(self, issue_type: str) -> int:
        return int(self.change_priorities.get(issue_type, 0))

    def decide(
        self,
        consumer_tier: str,
        level: str,
        *,
        operation: str = "",
        field_path: str = "",
    ) -> PolicyDecision:
        tier = consumer_tier.lower()
        normalized_level = level.lower()
        candidates: list[tuple[int, int, dict[str, Any]]] = []
        for index, rule in enumerate(self.rules):
            if not self._rule_matches(rule, tier, normalized_level, operation, field_path):
                continue
            candidates.append((int(rule.get("_priority", 0)), -index, rule))
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
            rule = candidates[0][2]
            return PolicyDecision(
                decision=rule["_decision"],
                reason_code=rule["_reason_code"],
                default_applied=False,
                rule_index=rule["_index"],
                message=rule["_message"],
            )

        if self.severity(normalized_level) <= 0:
            return PolicyDecision(
                decision="allow",
                reason_code="COMPATIBLE_CHANGE",
                default_applied=False,
                rule_index=None,
                message="change is natively compatible",
            )

        return PolicyDecision(
            decision=self.default_decision,
            reason_code=self.default_reason_code,
            default_applied=True,
            rule_index=None,
            message=self.default_message,
        )

    def to_summary(self) -> dict[str, Any]:
        return {
            "allowed_types": list(self.allowed_types),
            "change_levels": {
                key: value for key, value in sorted(self.change_levels.items())
            },
            "change_priorities": {
                key: value for key, value in sorted(self.change_priorities.items())
            },
            "default_decision": self.default_decision,
            "default_message": self.default_message,
            "default_reason_code": self.default_reason_code,
            "digest": self.digest,
            "levels": dict(sorted(self.levels.items())),
            "policy_version": self.policy_version,
            "source": self.source,
        }

    def _parse_rules(self, raw_rules: Any) -> list[dict[str, Any]]:
        rules: list[dict[str, Any]] = []
        if isinstance(raw_rules, dict):
            for tier, level_map in raw_rules.items():
                if not isinstance(level_map, dict):
                    raise PolicyError(
                        "mapping-style rules must contain level objects",
                        f"/rules/{tier}",
                    )
                for level, body in level_map.items():
                    rule = {
                        "consumer_tier": tier,
                        "compatibility_level": level,
                    }
                    if isinstance(body, str):
                        rule["decision"] = body
                    elif isinstance(body, dict):
                        rule.update(body)
                    else:
                        raise PolicyError(
                            "rule body must be a string or object",
                            f"/rules/{tier}/{level}",
                        )
                    rules.append(rule)
        elif isinstance(raw_rules, list):
            for index, item in enumerate(raw_rules):
                if not isinstance(item, dict):
                    raise PolicyError(
                        "each rule must be an object",
                        f"/rules/{index}",
                    )
                rule = dict(item)
                if "when" in rule and isinstance(rule["when"], dict):
                    merged = dict(rule["when"])
                    merged.update({k: v for k, v in rule.items() if k != "when"})
                    rule = merged
                rules.append(rule)
        else:
            raise PolicyError("policy.rules must be a list or object", "/rules")

        parsed: list[dict[str, Any]] = []
        for index, rule in enumerate(rules):
            tier = rule.get(
                "consumer_tier",
                rule.get("tier", rule.get("consumer_level", "*")),
            )
            level = rule.get(
                "compatibility_level",
                rule.get("level", rule.get("compatibility", "*")),
            )
            if not isinstance(tier, str) or not isinstance(level, str):
                raise PolicyError(
                    "rule consumer_tier and compatibility_level must be strings",
                    f"/rules/{index}",
                )
            decision_raw = rule.get(
                "decision",
                rule.get("action", rule.get("result", "")),
            )
            decision = self._normalize_decision(decision_raw, f"/rules/{index}/decision")
            reason_code = str(
                rule.get(
                    "reason_code",
                    rule.get("waiver_reason_code", rule.get("reason", "")),
                )
            ).strip()
            if decision == "exempt" and not reason_code:
                raise PolicyError(
                    "exempt rules must declare a reason_code",
                    f"/rules/{index}/reason_code",
                )
            if not reason_code:
                reason_code = {
                    "block": "POLICY_BLOCK",
                    "warn": "POLICY_WARN",
                    "allow": "POLICY_ALLOW",
                    "exempt": "POLICY_EXEMPT",
                }[decision]
            priority = rule.get("priority", 0)
            if not isinstance(priority, int):
                raise PolicyError(
                    "rule priority must be an integer",
                    f"/rules/{index}/priority",
                )
            normalized = dict(rule)
            normalized.update(
                {
                    "_decision": decision,
                    "_index": index,
                    "_message": str(rule.get("message", "")),
                    "_priority": priority,
                    "_reason_code": reason_code,
                    "compatibility_level": level.lower(),
                    "consumer_tier": tier.lower(),
                }
            )
            parsed.append(normalized)
        return parsed

    def _normalize_decision(self, value: Any, pointer: str) -> str:
        decision = DECISION_ALIASES.get(str(value).lower())
        if decision is None:
            raise PolicyError(
                f"unsupported decision {value!r}; expected block, warn, exempt, or allow",
                pointer,
            )
        return decision

    def _rule_matches(
        self,
        rule: dict[str, Any],
        tier: str,
        level: str,
        operation: str,
        field_path: str,
    ) -> bool:
        if not self._pattern_matches(rule["consumer_tier"], tier):
            return False
        if not self._pattern_matches(rule["compatibility_level"], level):
            return False
        operation_rule = rule.get("operation")
        if operation_rule and not self._pattern_matches(str(operation_rule), operation):
            return False
        field_rule = rule.get("field_path")
        if field_rule and not self._pattern_matches(str(field_rule), field_path):
            return False
        return True

    @staticmethod
    def _pattern_matches(pattern: str, value: str) -> bool:
        pattern = pattern.lower()
        value = value.lower()
        if pattern in {"*", "all", "any", "default"}:
            return True
        if pattern.endswith("*"):
            return value.startswith(pattern[:-1])
        return pattern == value

    @staticmethod
    def _location_selectors(location: str) -> list[str]:
        selectors = [location]
        if location.startswith("request."):
            selectors.append("request.*")
            selectors.append("request")
        elif location.startswith("response."):
            parts = location.split(".")
            if len(parts) >= 2:
                selectors.append(f"response.{parts[1]}")
                selectors.append(f"response.{parts[1]}.*")
            selectors.append("response.*")
            selectors.append("response")
        selectors.append("default")
        return selectors
