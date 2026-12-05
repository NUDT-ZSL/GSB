"""Deterministic mirror sampling. Mirror decisions never affect routing."""

from __future__ import annotations

from typing import Any

from .hashing import mirror_sample_value
from .validation import matcher_matches


def find_mirror_rule(message: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    for rule in rules:
        version_match = matcher_matches(message["firmware_version"], rule["match"]["firmware_version"])
        digest_match = matcher_matches(message["config_digest"], rule["match"]["config_digest"])
        if version_match and digest_match:
            return rule
    return None


def evaluate_mirror(message: dict[str, Any], routing: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    rule = find_mirror_rule(message, rules)
    main_conclusion = {
        "main_route_decision": routing.get("route_decision"),
        "main_decision_label": routing.get("decision_label"),
        "main_target_service_id": routing.get("target_service_id"),
        "main_rule_id": routing.get("rule_id"),
    }
    if rule is None:
        return {
            "message_id": message["message_id"],
            "mirror_selected": False,
            "decision": "MIRROR_SKIP",
            "decision_label": "不镜像",
            "reason_code": "NO_MATCHING_MIRROR_RULE",
            "mirror_rule_id": None,
            "mirror_percentage": None,
            "mirror_sample": None,
            "shadow_service_id": None,
            **main_conclusion,
        }

    sample = mirror_sample_value(
        rule["rule_id"],
        rule["sample_salt"],
        int(message["logical_epoch_ms"]),
    )
    percentage = int(rule["mirror_percentage"])
    selected = sample < percentage
    return {
        "message_id": message["message_id"],
        "mirror_selected": selected,
        "decision": "MIRROR_COPY" if selected else "MIRROR_SKIP",
        "decision_label": "旁路复制到影子服务" if selected else "按采样值不镜像",
        "reason_code": None,
        "mirror_rule_id": rule["rule_id"],
        "mirror_rule_name": rule["name"],
        "mirror_percentage": percentage,
        "mirror_sample": sample,
        "sample_interval": [0, percentage],
        "shadow_service_id": rule["shadow_service_id"],
        "sample_material_epoch_ms": int(message["logical_epoch_ms"]),
        **main_conclusion,
    }
