"""Validation for routing, mirror, batch configuration and telemetry."""

from __future__ import annotations

from typing import Any

from .timeutils import parse_logical_time

REQUIRED_MESSAGE_FIELDS = (
    "message_id",
    "terminal_id",
    "firmware_version",
    "config_digest",
    "logical_time",
)

IDENTIFIER_FIELDS = {"message_id", "terminal_id", "firmware_version", "config_digest"}

ROUTE_KIND_ALIASES = {
    "primary": "primary",
    "main": "primary",
    "old": "primary",
    "legacy": "primary",
    "coordinator_primary": "primary",
    "new_version": "new_version",
    "new": "new_version",
    "canary": "new_version",
    "gray": "new_version",
    "grey": "new_version",
    "coordinator_new": "new_version",
}


def issue(code: str, message: str, location: str, severity: str = "error") -> dict[str, str]:
    return {
        "code": code,
        "severity": severity,
        "location": location,
        "message": message,
    }


def normalize_matcher(value: Any, field_name: str, location: str, issues: list[dict[str, str]]) -> dict[str, Any]:
    if value is None:
        return {"field": field_name, "patterns": ["*"]}
    if isinstance(value, str):
        patterns = [value.strip()]
    elif isinstance(value, list):
        patterns = []
        for index, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                issues.append(
                    issue(
                        "INVALID_MATCH_PATTERN",
                        f"{field_name} 匹配项[{index}] 必须是非空字符串",
                        f"{location}.match.{field_name}[{index}]",
                    )
                )
            else:
                patterns.append(item.strip())
    else:
        issues.append(
            issue(
                "INVALID_MATCH_PATTERN",
                f"{field_name} 匹配条件必须是字符串、字符串列表或省略",
                f"{location}.match.{field_name}",
            )
        )
        patterns = ["*"]
    if not patterns:
        patterns = ["*"]
    return {"field": field_name, "patterns": patterns}


def matcher_matches(actual: str, matcher: dict[str, Any]) -> bool:
    patterns = matcher.get("patterns", ["*"])
    return "*" in patterns or actual in patterns


def normalize_target_manifest(raw: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    targets: dict[str, dict[str, Any]] = {}
    if raw is None:
        return targets, issues
    if isinstance(raw, dict):
        raw_list = raw.get("targets", raw.get("instances", []))
    elif isinstance(raw, list):
        raw_list = raw
    else:
        issues.append(issue("TARGET_MANIFEST_INVALID", "目标服务实例清单必须是对象或数组", "targets.json"))
        return targets, issues

    for index, target in enumerate(raw_list):
        location = f"targets[{index}]"
        if not isinstance(target, dict):
            issues.append(issue("TARGET_INVALID", "目标实例必须是对象", location))
            continue
        service_id = target.get("service_id") or target.get("id")
        if not isinstance(service_id, str) or not service_id.strip():
            issues.append(issue("TARGET_ID_MISSING", "目标实例缺少 service_id", f"{location}.service_id"))
            continue
        service_id = service_id.strip()
        if service_id in targets:
            issues.append(issue("TARGET_ID_DUPLICATE", f"目标实例标识重复: {service_id}", f"{location}.service_id"))
        targets[service_id] = dict(target)
        targets[service_id]["service_id"] = service_id
    return targets, issues


def validate_routing_config(raw: Any, target_manifest: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    target_manifest = target_manifest or {}
    issues: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    rules: list[dict[str, Any]] = []

    if not isinstance(raw, dict):
        return {
            "valid": False,
            "errors": [issue("ROUTING_CONFIG_INVALID", "灰度路由配置根节点必须是 JSON 对象", "routing_rules.json")],
            "warnings": warnings,
            "rules": rules,
        }

    raw_rules = raw.get("rules", raw.get("routing_rules"))
    if not isinstance(raw_rules, list) or not raw_rules:
        issues.append(issue("ROUTING_RULES_MISSING", "路由配置必须包含非空 rules 数组", "routing_rules.json.rules"))
        return {"valid": False, "errors": issues, "warnings": warnings, "rules": rules}

    seen_rule_ids: set[str] = set()
    for index, rule in enumerate(raw_rules):
        location = f"routing_rules.json.rules[{index}]"
        if not isinstance(rule, dict):
            issues.append(issue("RULE_INVALID", "路由规则必须是对象", location))
            continue

        rule_id = rule.get("rule_id") or rule.get("id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            issues.append(issue("RULE_ID_MISSING", "路由规则缺少 rule_id", f"{location}.rule_id"))
            rule_id = f"RULE-INDEX-{index:03d}"
        else:
            rule_id = rule_id.strip()
            if rule_id in seen_rule_ids:
                issues.append(issue("RULE_ID_DUPLICATE", f"路由规则编号重复: {rule_id}", f"{location}.rule_id"))
            seen_rule_ids.add(rule_id)

        priority = rule.get("priority", 100)
        if isinstance(priority, bool) or not isinstance(priority, int):
            issues.append(issue("RULE_PRIORITY_INVALID", "priority 必须是整数", f"{location}.priority"))
            priority = 100

        match_raw = rule.get("match", {})
        if match_raw is None:
            match_raw = {}
        if not isinstance(match_raw, dict):
            issues.append(issue("RULE_MATCH_INVALID", "match 必须是对象", f"{location}.match"))
            match_raw = {}
        version_matcher = normalize_matcher(
            match_raw.get("firmware_version"), "firmware_version", location, issues
        )
        digest_matcher = normalize_matcher(
            match_raw.get("config_digest"), "config_digest", location, issues
        )

        raw_targets = rule.get("targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            issues.append(issue("RULE_TARGETS_MISSING", "路由规则必须包含非空 targets 数组", f"{location}.targets"))
            continue

        normalized_targets: list[dict[str, Any]] = []
        percentage_sum = 0
        seen_target_ids: set[str] = set()
        for target_index, target in enumerate(raw_targets):
            target_location = f"{location}.targets[{target_index}]"
            if not isinstance(target, dict):
                issues.append(issue("RULE_TARGET_INVALID", "路由目标必须是对象", target_location))
                continue

            service_id = target.get("service_id") or target.get("target_service_id") or target.get("id")
            if not isinstance(service_id, str) or not service_id.strip():
                issues.append(issue("ROUTE_TARGET_ID_MISSING", "路由目标缺少 service_id", f"{target_location}.service_id"))
                continue
            service_id = service_id.strip()
            if service_id in seen_target_ids:
                issues.append(issue("ROUTE_TARGET_DUPLICATE", f"同一规则内目标实例重复: {service_id}", target_location))
            seen_target_ids.add(service_id)
            if target_manifest and service_id not in target_manifest:
                issues.append(
                    issue(
                        "TARGET_NOT_IN_MANIFEST",
                        f"路由目标 {service_id} 不在目标服务实例清单中",
                        f"{target_location}.service_id",
                    )
                )

            percentage = target.get("percentage")
            if isinstance(percentage, bool) or not isinstance(percentage, int):
                issues.append(
                    issue(
                        "PERCENTAGE_NOT_INTEGER",
                        f"目标 {service_id} 的 percentage 必须是整数",
                        f"{target_location}.percentage",
                    )
                )
            elif percentage < 0 or percentage > 100:
                issues.append(
                    issue(
                        "PERCENTAGE_OUT_OF_RANGE",
                        f"目标 {service_id} 的百分比 {percentage} 越界，允许范围为 0..100",
                        f"{target_location}.percentage",
                    )
                )
            else:
                percentage_sum += percentage

            route_kind_raw = target.get("route_kind") or target.get("decision") or target.get("role")
            route_kind = ROUTE_KIND_ALIASES.get(str(route_kind_raw).strip().lower() if route_kind_raw else "")
            if route_kind is None:
                issues.append(
                    issue(
                        "ROUTE_KIND_INVALID",
                        f"目标 {service_id} 的 route_kind 必须是 primary 或 new_version",
                        f"{target_location}.route_kind",
                    )
                )
                route_kind = "primary"

            normalized_targets.append(
                {
                    "service_id": service_id,
                    "route_kind": route_kind,
                    "percentage": percentage if isinstance(percentage, int) and not isinstance(percentage, bool) else 0,
                    "name": target.get("name") or target_manifest.get(service_id, {}).get("service_name"),
                }
            )

        if percentage_sum != 100:
            issues.append(
                issue(
                    "PERCENTAGE_SUM_INVALID",
                    f"规则 {rule_id} 各目标百分比之和为 {percentage_sum}，必须等于 100",
                    f"{location}.targets",
                )
            )

        rules.append(
            {
                "rule_id": rule_id,
                "name": rule.get("name") or rule_id,
                "priority": priority,
                "source_index": index,
                "match": {
                    "firmware_version": version_matcher,
                    "config_digest": digest_matcher,
                },
                "targets": normalized_targets,
            }
        )

    rules.sort(key=lambda item: (item["priority"], item["source_index"]))
    if not any(
        matcher_matches("*", rule["match"]["firmware_version"])
        and matcher_matches("*", rule["match"]["config_digest"])
        for rule in rules
    ):
        warnings.append(
            issue(
                "NO_CATCH_ALL_ROUTE_RULE",
                "没有匹配全部版本和配置摘要的兜底规则；未命中规则的消息将被拒绝路由",
                "routing_rules.json.rules",
                severity="warning",
            )
        )

    return {"valid": not issues, "errors": issues, "warnings": warnings, "rules": rules}


def validate_mirror_config(raw: Any, target_manifest: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    target_manifest = target_manifest or {}
    issues: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    if not isinstance(raw, dict):
        return {"valid": False, "errors": [issue("MIRROR_CONFIG_INVALID", "镜像配置根节点必须是对象", "mirror_rules.json")], "warnings": warnings, "rules": []}

    if isinstance(raw.get("mirror_rules"), list):
        raw_rules = raw["mirror_rules"]
        container = "mirror_rules.json.mirror_rules"
    elif raw.get("rule_id") or raw.get("mirror_percentage") is not None:
        raw_rules = [raw]
        container = "mirror_rules.json"
    else:
        issues.append(issue("MIRROR_RULES_MISSING", "镜像配置必须包含 mirror_rules 数组或单条规则字段", "mirror_rules.json"))
        return {"valid": False, "errors": issues, "warnings": warnings, "rules": []}

    rules: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, rule in enumerate(raw_rules):
        location = f"{container}[{index}]" if container.endswith("mirror_rules") else container
        if not isinstance(rule, dict):
            issues.append(issue("MIRROR_RULE_INVALID", "镜像规则必须是对象", location))
            continue
        rule_id = rule.get("rule_id") or rule.get("id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            issues.append(issue("MIRROR_RULE_ID_MISSING", "镜像规则缺少 rule_id", f"{location}.rule_id"))
            rule_id = f"MIRROR-RULE-INDEX-{index:03d}"
        else:
            rule_id = rule_id.strip()
            if rule_id in seen_ids:
                issues.append(issue("MIRROR_RULE_ID_DUPLICATE", f"镜像规则编号重复: {rule_id}", f"{location}.rule_id"))
            seen_ids.add(rule_id)

        percentage = rule.get("mirror_percentage", rule.get("percentage"))
        if isinstance(percentage, bool) or not isinstance(percentage, int):
            issues.append(issue("MIRROR_PERCENTAGE_INVALID", "mirror_percentage 必须是整数", f"{location}.mirror_percentage"))
            percentage = 0
        elif percentage < 0 or percentage > 100:
            issues.append(issue("MIRROR_PERCENTAGE_OUT_OF_RANGE", f"镜像比例 {percentage} 越界，允许范围为 0..100", f"{location}.mirror_percentage"))

        shadow_service_id = rule.get("shadow_service_id") or rule.get("target_service_id")
        if not isinstance(shadow_service_id, str) or not shadow_service_id.strip():
            issues.append(issue("SHADOW_TARGET_MISSING", "镜像规则缺少 shadow_service_id", f"{location}.shadow_service_id"))
        else:
            shadow_service_id = shadow_service_id.strip()
            if target_manifest and shadow_service_id not in target_manifest:
                issues.append(issue("SHADOW_TARGET_NOT_IN_MANIFEST", f"影子服务 {shadow_service_id} 不在目标实例清单中", f"{location}.shadow_service_id"))
            elif target_manifest:
                kind = str(target_manifest[shadow_service_id].get("kind", "")).lower()
                if kind and "shadow" not in kind and "mirror" not in kind:
                    warnings.append(issue("SHADOW_TARGET_KIND_UNEXPECTED", f"镜像目标 {shadow_service_id} 的清单类型为 {kind}，通常应为 shadow", f"{location}.shadow_service_id", severity="warning"))

        priority = rule.get("priority", 100)
        if isinstance(priority, bool) or not isinstance(priority, int):
            issues.append(issue("MIRROR_PRIORITY_INVALID", "priority 必须是整数", f"{location}.priority"))
            priority = 100

        match_raw = rule.get("match", {}) or {}
        if not isinstance(match_raw, dict):
            issues.append(issue("MIRROR_MATCH_INVALID", "match 必须是对象", f"{location}.match"))
            match_raw = {}
        version_matcher = normalize_matcher(match_raw.get("firmware_version"), "firmware_version", location, issues)
        digest_matcher = normalize_matcher(match_raw.get("config_digest"), "config_digest", location, issues)

        rules.append(
            {
                "rule_id": rule_id,
                "name": rule.get("name") or rule_id,
                "priority": priority,
                "source_index": index,
                "mirror_percentage": percentage,
                "sample_salt": str(rule.get("sample_salt") or "greenhouse-default-mirror-salt"),
                "shadow_service_id": shadow_service_id if isinstance(shadow_service_id, str) else "",
                "match": {"firmware_version": version_matcher, "config_digest": digest_matcher},
            }
        )

    rules.sort(key=lambda item: (item["priority"], item["source_index"]))
    return {"valid": not issues, "errors": issues, "warnings": warnings, "rules": rules}


def validate_batch_config(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"valid": True, "errors": [], "warnings": [], "batch_capacity": 12}
    if not isinstance(raw, dict):
        return {"valid": False, "errors": [issue("BATCH_CONFIG_INVALID", "批次配置根节点必须是对象", "batch_config.json")], "warnings": [], "batch_capacity": 12}
    capacity = raw.get("batch_capacity", raw.get("capacity", 12))
    if isinstance(capacity, bool) or not isinstance(capacity, int):
        return {"valid": False, "errors": [issue("BATCH_CAPACITY_INVALID", "batch_capacity 必须是正整数", "batch_config.json.batch_capacity")], "warnings": [], "batch_capacity": 12}
    if capacity <= 0 or capacity > 100000:
        return {"valid": False, "errors": [issue("BATCH_CAPACITY_OUT_OF_RANGE", "batch_capacity 必须在 1..100000 之间", "batch_config.json.batch_capacity")], "warnings": [], "batch_capacity": 12}
    return {"valid": True, "errors": [], "warnings": [], "batch_capacity": capacity}


def validate_message(
    raw: Any,
    source_index: int,
    previous_epoch_ms: int | None,
    seen_message_ids: set[str],
) -> tuple[dict[str, Any], int | None]:
    """Validate one telemetry record.

    Returns the diagnostic row and the latest parseable logical epoch.
    """
    location = f"telemetry[{source_index}]"
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    normalized: dict[str, Any] = {
        "source_index": source_index,
        "message_id": None,
        "terminal_id": None,
        "firmware_version": None,
        "config_digest": None,
        "logical_time_raw": None,
        "logical_epoch_ms": None,
        "logical_time": None,
        "measurement": None,
        "extra": {},
    }

    if not isinstance(raw, dict):
        errors.append(issue("MESSAGE_NOT_OBJECT", "遥测消息必须是 JSON 对象", location))
        return {
            "source_index": source_index,
            "message_id": None,
            "terminal_id": None,
            "status": "rejected",
            "stage": "validation",
            "errors": errors,
            "warnings": warnings,
        }, previous_epoch_ms

    for field in REQUIRED_MESSAGE_FIELDS:
        field_location = f"{location}.{field}"
        value = raw.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors.append(issue("MISSING_FIELD", f"必填字段 {field} 缺失或为空", field_location))
            continue
        if field in IDENTIFIER_FIELDS:
            normalized[field] = str(value).strip()
        else:
            normalized["logical_time_raw"] = value
            try:
                epoch_ms = parse_logical_time(value)
                normalized["logical_epoch_ms"] = epoch_ms
                from .timeutils import format_logical_time

                normalized["logical_time"] = format_logical_time(epoch_ms)
            except (ValueError, TypeError, OverflowError) as exc:
                errors.append(issue("INVALID_LOGICAL_TIME", f"逻辑时刻无法解析: {exc}", field_location))

    message_id = normalized["message_id"]
    if message_id and message_id in seen_message_ids:
        errors.append(issue("DUPLICATE_MESSAGE_ID", f"消息标识重复: {message_id}", f"{location}.message_id"))
    if message_id:
        seen_message_ids.add(message_id)

    epoch_ms = normalized["logical_epoch_ms"]
    latest_epoch = previous_epoch_ms
    if epoch_ms is not None:
        if previous_epoch_ms is not None and epoch_ms < previous_epoch_ms:
            errors.append(
                issue(
                    "LOGICAL_TIME_NOT_MONOTONIC",
                    f"逻辑时刻 {normalized['logical_time']} 早于上一条消息时刻 "
                    f"{format_logical_time(previous_epoch_ms)}",
                    f"{location}.logical_time",
                )
            )
        latest_epoch = epoch_ms

    if "measurement" in raw:
        normalized["measurement"] = raw.get("measurement")
    known_fields = set(REQUIRED_MESSAGE_FIELDS) | {"measurement"}
    normalized["extra"] = {key: value for key, value in raw.items() if key not in known_fields}

    diagnostic = {
        "source_index": source_index,
        "message_id": message_id,
        "terminal_id": normalized["terminal_id"],
        "firmware_version": normalized["firmware_version"],
        "config_digest": normalized["config_digest"],
        "logical_time": normalized["logical_time"],
        "logical_epoch_ms": epoch_ms,
        "status": "accepted" if not errors else "rejected",
        "stage": "validation",
        "errors": errors,
        "warnings": warnings,
        "record": normalized,
    }
    return diagnostic, latest_epoch
