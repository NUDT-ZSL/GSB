"""Stable hash-bucket gray routing."""

from __future__ import annotations

from typing import Any

from .hashing import routing_bucket
from .validation import matcher_matches


def find_routing_rule(message: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any] | None:
    for rule in rules:
        version_match = matcher_matches(message["firmware_version"], rule["match"]["firmware_version"])
        digest_match = matcher_matches(message["config_digest"], rule["match"]["config_digest"])
        if version_match and digest_match:
            return rule
    return None


def route_message(message: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    rule = find_routing_rule(message, rules)
    base = {
        "message_id": message["message_id"],
        "terminal_id": message["terminal_id"],
        "firmware_version": message["firmware_version"],
        "config_digest": message["config_digest"],
        "logical_time": message["logical_time"],
        "logical_epoch_ms": message["logical_epoch_ms"],
    }
    if rule is None:
        return {
            **base,
            "status": "rejected",
            "reject_code": "NO_MATCHING_ROUTING_RULE",
            "reject_reason": "没有按固件版本与配置摘要匹配到任何灰度路由规则",
            "routing_bucket": routing_bucket(message["terminal_id"], message["config_digest"]),
            "rule_id": None,
            "rule_name": None,
            "interval_start": None,
            "interval_end": None,
            "target_service_id": None,
            "route_kind": None,
            "route_decision": "UNROUTED",
            "decision_label": "未路由",
        }

    bucket = routing_bucket(message["terminal_id"], message["config_digest"])
    cursor = 0
    for target in rule["targets"]:
        interval_start = cursor
        interval_end = cursor + int(target["percentage"])
        if interval_start <= bucket < interval_end:
            is_new = target["route_kind"] == "new_version"
            return {
                **base,
                "status": "routed",
                "reject_code": None,
                "reject_reason": None,
                "routing_bucket": bucket,
                "hash_material": f"{message['terminal_id']}{message['config_digest']}",
                "rule_id": rule["rule_id"],
                "rule_name": rule["name"],
                "rule_priority": rule["priority"],
                "matched_match": rule["match"],
                "matched_rule": rule,
                "interval_start": interval_start,
                "interval_end": interval_end,
                "target_percentage": target["percentage"],
                "target_service_id": target["service_id"],
                "route_kind": target["route_kind"],
                "route_decision": "ROUTE_NEW_VERSION" if is_new else "ROUTE_PRIMARY",
                "decision_label": "新版本协调服务" if is_new else "主路协调服务",
            }
        cursor = interval_end

    return {
        **base,
        "status": "rejected",
        "reject_code": "ROUTING_INTERVAL_NOT_FOUND",
        "reject_reason": f"哈希落点 {bucket} 未落入规则 {rule['rule_id']} 的任何百分比区间",
        "routing_bucket": bucket,
        "rule_id": rule["rule_id"],
        "rule_name": rule["name"],
        "interval_start": None,
        "interval_end": None,
        "target_service_id": None,
        "route_kind": None,
        "route_decision": "UNROUTED",
        "decision_label": "未路由",
    }
