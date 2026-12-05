"""Terminal-centric and firmware-version diagnostic views."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .timeutils import current_utc_iso


def build_terminal_diagnostic_view(
    adjudications: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    consistency_report: dict[str, Any],
    expected_verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    batch_by_message: dict[str, int] = {}
    batch_range_by_no: dict[int, dict[str, Any]] = {}
    for batch in batches:
        batch_range_by_no[batch["batch_no"]] = {
            "batch_code": batch["batch_code"],
            "first_logical_time": batch["first_logical_time"],
            "last_logical_time": batch["last_logical_time"],
            "message_count": batch["message_count"],
        }
        for message_id in batch["message_ids"]:
            batch_by_message[message_id] = batch["batch_no"]

    issue_by_message: dict[str, dict[str, Any]] = {}
    for batch_report in consistency_report.get("batch_reports", []):
        for issue in batch_report.get("issues", []):
            issue_by_message[issue["message_id"]] = issue

    route_deviation_by_message: dict[str, dict[str, Any]] = {}
    if expected_verification:
        for mismatch in expected_verification.get("mismatches", []):
            message_id = mismatch.get("message_id")
            if message_id:
                route_deviation_by_message[message_id] = mismatch

    terminals: dict[str, dict[str, Any]] = {}
    version_groups: dict[str, dict[str, Any]] = {}
    config_groups: dict[str, dict[str, Any]] = {}

    def version_group(firmware_version: str) -> dict[str, Any]:
        if firmware_version not in version_groups:
            version_groups[firmware_version] = {
                "firmware_version": firmware_version,
                "terminal_ids": set(),
                "message_count": 0,
                "route_decision_counts": Counter(),
                "target_service_counts": Counter(),
                "routing_rule_ids": set(),
                "mirror_message_count": 0,
                "mirror_rule_ids": set(),
                "batch_numbers": set(),
                "inconsistent_batch_numbers": set(),
                "inconsistent_terminal_ids": set(),
                "issue_count": 0,
                "route_deviation_count": 0,
            }
        return version_groups[firmware_version]

    def config_group(firmware_version: str, config_digest: str) -> dict[str, Any]:
        key = f"{firmware_version} | {config_digest}"
        if key not in config_groups:
            config_groups[key] = {
                "firmware_version": firmware_version,
                "config_digest": config_digest,
                "terminal_ids": set(),
                "message_count": 0,
                "route_decision_counts": Counter(),
                "mirror_message_count": 0,
                "batch_numbers": set(),
                "inconsistent_batch_numbers": set(),
                "issue_count": 0,
            }
        return config_groups[key]

    for adjudication in adjudications:
        message = adjudication["message"]
        routing = adjudication["routing"]
        mirror = adjudication["mirror"]
        terminal_id = message["terminal_id"]
        firmware_version = message["firmware_version"]
        config_digest = message["config_digest"]
        message_id = message["message_id"]
        batch_no = batch_by_message.get(message_id)
        issue = issue_by_message.get(message_id)
        route_deviation = route_deviation_by_message.get(message_id)

        terminal = terminals.setdefault(
            terminal_id,
            {
                "terminal_id": terminal_id,
                "message_count": 0,
                "firmware_version_counts": Counter(),
                "config_digest_counts": Counter(),
                "route_decision_counts": Counter(),
                "target_service_counts": Counter(),
                "routing_rule_ids": set(),
                "mirror_message_count": 0,
                "mirror_rule_counts": Counter(),
                "batch_memberships": [],
                "batch_numbers": set(),
                "consistency_issues": [],
                "inconsistent_batch_numbers": set(),
                "inconsistent_firmware_versions": set(),
                "route_deviations": [],
                "classification": "HEALTHY",
            },
        )
        terminal["message_count"] += 1
        terminal["firmware_version_counts"][firmware_version] += 1
        terminal["config_digest_counts"][config_digest] += 1
        terminal["route_decision_counts"][routing["route_decision"]] += 1
        terminal["target_service_counts"][routing["target_service_id"]] += 1
        if routing.get("rule_id"):
            terminal["routing_rule_ids"].add(routing["rule_id"])

        group = version_group(firmware_version)
        group["terminal_ids"].add(terminal_id)
        group["message_count"] += 1
        group["route_decision_counts"][routing["route_decision"]] += 1
        group["target_service_counts"][routing["target_service_id"]] += 1
        if routing.get("rule_id"):
            group["routing_rule_ids"].add(routing["rule_id"])
        config = config_group(firmware_version, config_digest)
        config["terminal_ids"].add(terminal_id)
        config["message_count"] += 1
        config["route_decision_counts"][routing["route_decision"]] += 1

        if mirror.get("mirror_selected"):
            terminal["mirror_message_count"] += 1
            if mirror.get("mirror_rule_id"):
                terminal["mirror_rule_counts"][mirror["mirror_rule_id"]] += 1
            group["mirror_message_count"] += 1
            if mirror.get("mirror_rule_id"):
                group["mirror_rule_ids"].add(mirror["mirror_rule_id"])
            config["mirror_message_count"] += 1

        if batch_no is not None:
            terminal["batch_numbers"].add(batch_no)
            terminal["batch_memberships"].append(
                {
                    "batch_no": batch_no,
                    "batch_code": batch_range_by_no[batch_no]["batch_code"],
                    "message_id": message_id,
                    "logical_time": message["logical_time"],
                    "mirror_rule_id": mirror.get("mirror_rule_id"),
                }
            )
            group["batch_numbers"].add(batch_no)
            config["batch_numbers"].add(batch_no)

        if issue is not None:
            terminal["consistency_issues"].append(
                {
                    "message_id": message_id,
                    "batch_no": issue["batch_no"],
                    "batch_code": issue["batch_code"],
                    "issue_type": issue["issue_type"],
                    "category": issue["category"],
                    "firmware_version": firmware_version,
                    "config_digest": config_digest,
                    "logical_time": message["logical_time"],
                }
            )
            terminal["inconsistent_batch_numbers"].add(issue["batch_no"])
            terminal["inconsistent_firmware_versions"].add(firmware_version)
            group["issue_count"] += 1
            group["inconsistent_batch_numbers"].add(issue["batch_no"])
            group["inconsistent_terminal_ids"].add(terminal_id)
            config["issue_count"] += 1
            config["inconsistent_batch_numbers"].add(issue["batch_no"])

        if route_deviation is not None:
            terminal["route_deviations"].append(route_deviation)
            group["route_deviation_count"] += 1

    terminal_views: list[dict[str, Any]] = []
    inconsistent_terminals: list[dict[str, Any]] = []
    for terminal_id in sorted(terminals):
        view = terminals[terminal_id]
        has_route_deviation = bool(view["route_deviations"])
        has_mirror_issue = bool(view["consistency_issues"])
        if has_route_deviation and has_mirror_issue:
            classification = "ROUTING_AND_MIRROR_ISSUE"
            assessment = "同时存在路由真值偏差和镜像复制不一致，需要先核对路由规则与哈希落点"
        elif has_route_deviation:
            classification = "ROUTING_DEVIATION"
            assessment = "主路路由结果与独立期望不一致，属于灰度路由判定偏差"
        elif has_mirror_issue:
            classification = "MIRROR_COPY_ISSUE"
            assessment = "主路路由与期望一致，但影子回执存在缺失或重复，属于镜像复制问题"
        else:
            classification = "HEALTHY"
            assessment = "路由与镜像归属均一致"

        terminal_view = {
            "terminal_id": terminal_id,
            "classification": classification,
            "diagnostic_assessment": assessment,
            "message_count": view["message_count"],
            "firmware_version_groups": dict(view["firmware_version_counts"]),
            "config_digests": sorted(view["config_digest_counts"]),
            "route_decision_counts": dict(view["route_decision_counts"]),
            "target_service_counts": dict(view["target_service_counts"]),
            "routing_rule_ids": sorted(view["routing_rule_ids"]),
            "mirror_message_count": view["mirror_message_count"],
            "mirror_rule_counts": dict(view["mirror_rule_counts"]),
            "batch_numbers": sorted(view["batch_numbers"]),
            "batch_memberships": sorted(
                view["batch_memberships"], key=lambda item: (item["batch_no"], item["logical_time"], item["message_id"])
            ),
            "consistency_issues": sorted(
                view["consistency_issues"],
                key=lambda item: (item["batch_no"], item["message_id"]),
            ),
            "inconsistent_batch_numbers": sorted(view["inconsistent_batch_numbers"]),
            "inconsistent_firmware_versions": sorted(view["inconsistent_firmware_versions"]),
            "route_deviations": view["route_deviations"],
        }
        terminal_views.append(terminal_view)
        if has_mirror_issue or has_route_deviation:
            inconsistent_terminals.append(
                {
                    "terminal_id": terminal_id,
                    "classification": classification,
                    "inconsistent_batch_numbers": terminal_view["inconsistent_batch_numbers"],
                    "firmware_version_groups": terminal_view["inconsistent_firmware_versions"],
                    "issue_count": len(terminal_view["consistency_issues"]),
                    "route_deviation_count": len(terminal_view["route_deviations"]),
                    "issues": terminal_view["consistency_issues"],
                }
            )

    version_group_views = []
    for firmware_version in sorted(version_groups):
        group = version_groups[firmware_version]
        version_group_views.append(
            {
                "firmware_version": firmware_version,
                "terminal_ids": sorted(group["terminal_ids"]),
                "message_count": group["message_count"],
                "route_decision_counts": dict(group["route_decision_counts"]),
                "target_service_counts": dict(group["target_service_counts"]),
                "routing_rule_ids": sorted(group["routing_rule_ids"]),
                "mirror_message_count": group["mirror_message_count"],
                "mirror_rule_ids": sorted(group["mirror_rule_ids"]),
                "batch_numbers": sorted(group["batch_numbers"]),
                "inconsistent_batch_numbers": sorted(group["inconsistent_batch_numbers"]),
                "inconsistent_terminal_ids": sorted(group["inconsistent_terminal_ids"]),
                "issue_count": group["issue_count"],
                "route_deviation_count": group["route_deviation_count"],
            }
        )

    config_group_views = []
    for key in sorted(config_groups):
        group = config_groups[key]
        config_group_views.append(
            {
                "firmware_version": group["firmware_version"],
                "config_digest": group["config_digest"],
                "terminal_ids": sorted(group["terminal_ids"]),
                "message_count": group["message_count"],
                "route_decision_counts": dict(group["route_decision_counts"]),
                "mirror_message_count": group["mirror_message_count"],
                "batch_numbers": sorted(group["batch_numbers"]),
                "inconsistent_batch_numbers": sorted(group["inconsistent_batch_numbers"]),
                "issue_count": group["issue_count"],
            }
        )

    mirror_issue_terminal_count = sum(1 for item in inconsistent_terminals if item["issue_count"] > 0)
    route_deviation_terminal_count = sum(1 for item in inconsistent_terminals if item["route_deviation_count"] > 0)
    return {
        "generated_at": current_utc_iso(),
        "terminal_count": len(terminal_views),
        "terminal_views": terminal_views,
        "version_groups": version_group_views,
        "config_groups": config_group_views,
        "inconsistent_terminals": inconsistent_terminals,
        "summary": {
            "healthy_terminal_count": sum(1 for view in terminal_views if view["classification"] == "HEALTHY"),
            "mirror_issue_terminal_count": mirror_issue_terminal_count,
            "route_deviation_terminal_count": route_deviation_terminal_count,
            "mixed_issue_terminal_count": sum(
                1 for item in inconsistent_terminals if item["issue_count"] > 0 and item["route_deviation_count"] > 0
            ),
            "inconsistent_batch_numbers": sorted(
                {batch_no for item in inconsistent_terminals for batch_no in item["inconsistent_batch_numbers"]}
            ),
        },
    }
