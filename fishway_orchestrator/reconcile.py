from __future__ import annotations

from typing import Any, Dict, List, Optional


ATTRIBUTION_VERSION_MISSING = "VERSION_SUBMISSION_MISSING"
ATTRIBUTION_NOTIFICATION_MISSED = "NOTIFICATION_MISSED"
ATTRIBUTION_READ_ADAPTATION_FAILED = "READ_VERSION_ADAPTATION_FAILED"
ATTRIBUTION_CONSISTENT = "CONSISTENT"
ATTRIBUTION_SUBSCRIPTION_INACTIVE = "SUBSCRIPTION_INACTIVE"


def _delivery_index(sample: Dict[str, Any]) -> Dict[tuple[str, str], List[Dict[str, Any]]]:
    index: Dict[tuple[str, str], List[Dict[str, Any]]] = {}
    for record in sample.get("delivery_records", []):
        key = (str(record.get("terminal_id")), str(record.get("config_id")))
        index.setdefault(key, []).append(record)
    for records in index.values():
        records.sort(key=lambda item: (int(item.get("logical_time", 0)), str(item.get("delivery_id", ""))))
    return index


def _snapshot_map(sample: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        str(item["terminal_id"]): item for item in sample.get("terminal_snapshots", [])
        if item.get("terminal_id")
    }


def _matches_delivery(delivery: Dict[str, Any], notification: Dict[str, Any]) -> bool:
    if delivery.get("decision_event_id") and notification.get("decision_event_id"):
        return str(delivery.get("decision_event_id")) == str(notification.get("decision_event_id"))
    if delivery.get("kind") != notification.get("kind"):
        return False
    if notification["kind"] in {"add", "modify"}:
        return delivery.get("target_version") == notification.get("to_version")
    if notification["kind"] == "withdraw":
        return (
            delivery.get("withdrawal_event_id") == notification.get("withdrawal_event_id")
            or delivery.get("target_version") == notification.get("from_version")
        )
    return False


def _expected_state(lineage_view: Dict[str, Any], notification: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    current = lineage_view.get("current_effective") or {}
    if notification is not None:
        if notification["kind"] == "withdraw":
            return {"state": "withdrawn", "version": None, "event_id": notification.get("withdrawal_event_id")}
        return {
            "state": "active",
            "version": notification.get("to_version"),
            "event_id": notification.get("decision_event_id"),
        }
    return {
        "state": current.get("state", "empty"),
        "version": current.get("version"),
        "event_id": (current or {}).get("event_id") or (current or {}).get("withdrawal_event_id"),
    }


def _actual_state(snapshot: Dict[str, Any], config_id: str) -> Dict[str, Any]:
    versions = snapshot.get("effective_versions") or {}
    states = snapshot.get("effective_states") or {}
    if config_id in versions:
        version = versions.get(config_id)
    else:
        version = None
    state = states.get(config_id)
    if state is None:
        state = "active" if isinstance(version, int) else "absent"
    errors = (snapshot.get("adaptation_errors") or {}).get(config_id)
    return {"state": state, "version": version, "adaptation_error": errors}


def _is_consistent(expected: Dict[str, Any], actual: Dict[str, Any]) -> bool:
    if expected["state"] == "withdrawn":
        return actual["state"] == "withdrawn" and actual["version"] is None
    if expected["state"] == "active":
        return actual["state"] in {"active", "applied"} and actual["version"] == expected["version"]
    return False


def _classify_inconsistency(
    lineage_view: Dict[str, Any],
    notification: Optional[Dict[str, Any]],
    expected: Dict[str, Any],
    actual: Dict[str, Any],
    latest_delivery: Optional[Dict[str, Any]],
    matching_delivery: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    accepted_versions = {
        int(node["version"]) for node in lineage_view.get("accepted_versions", [])
        if isinstance(node.get("version"), int)
    }
    suspect_versions: List[int] = []
    if isinstance(actual.get("version"), int):
        suspect_versions.append(int(actual["version"]))
    if latest_delivery and isinstance(latest_delivery.get("target_version"), int):
        suspect_versions.append(int(latest_delivery["target_version"]))
    missing_versions = [version for version in suspect_versions if version not in accepted_versions]
    if missing_versions:
        return {
            "attribution": ATTRIBUTION_VERSION_MISSING,
            "diagnosis": (
                f"终端实际生效或最近投递目标版本 {sorted(set(missing_versions))} 不在版本谱系中；"
                "对应提交被拒绝或缺失，属于版本提交错误，不是通知投递或终端适配问题。"
            ),
            "evidence": f"accepted_versions={sorted(accepted_versions)}; missing={sorted(set(missing_versions))}",
        }

    if notification is not None:
        if matching_delivery is None:
            return {
                "attribution": ATTRIBUTION_NOTIFICATION_MISSED,
                "diagnosis": (
                    f"已裁决应下发 {notification['kind']} 至 "
                    f"{notification.get('to_version') if notification['kind'] != 'withdraw' else notification.get('withdrawal_event_id')}，"
                    "但送达账目没有匹配通知记录，终端仍停留在旧读版本。"
                ),
                "evidence": f"expected_notification={notification['notification_id']}; latest_delivery={(latest_delivery or {}).get('delivery_id')}",
            }
        delivered = matching_delivery.get("delivery_status") == "delivered"
        ack_version = matching_delivery.get("ack_version")
        target_version = notification.get("to_version")
        acknowledged_target = (
            notification["kind"] == "withdraw"
            or ack_version == target_version
            or matching_delivery.get("ack_event_id") == notification.get("withdrawal_event_id")
        )
        adaptation_failed = (
            matching_delivery.get("adaptation_status") == "failed"
            or bool(actual.get("adaptation_error"))
            or matching_delivery.get("adaptation_status") not in {"applied", None}
        )
        if not delivered or not acknowledged_target:
            return {
                "attribution": ATTRIBUTION_NOTIFICATION_MISSED,
                "diagnosis": "存在投递记录但未成功送达或未确认目标版本，按通知遗漏/未达处理。",
                "evidence": f"delivery={matching_delivery.get('delivery_id')}; status={matching_delivery.get('delivery_status')}; ack={ack_version}",
            }
        if adaptation_failed or not _is_consistent(expected, actual):
            return {
                "attribution": ATTRIBUTION_READ_ADAPTATION_FAILED,
                "diagnosis": (
                    "目标通知已送达并被终端确认，但终端生效快照仍为旧版本或适配状态失败，"
                    "属于终端读版本/配置适配失败。"
                ),
                "evidence": f"delivery={matching_delivery.get('delivery_id')}; adaptation={matching_delivery.get('adaptation_status')}; error={actual.get('adaptation_error')}",
            }

    if actual.get("adaptation_error"):
        return {
            "attribution": ATTRIBUTION_READ_ADAPTATION_FAILED,
            "diagnosis": "终端快照报告了读版本适配错误，最终生效配置未切换到谱系当前版本。",
            "evidence": str(actual.get("adaptation_error")),
        }
    return {
        "attribution": "UNRESOLVED_RECONCILIATION",
        "diagnosis": "存在不一致但现有送达与谱系证据不足以归入三类已知原因。",
        "evidence": f"expected={expected}; actual={actual}",
    }


def build_reconciliation(
    sample: Dict[str, Any],
    lineage_report: Dict[str, Any],
    notification_report: Dict[str, Any],
    subscriptions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    deliveries = _delivery_index(sample)
    snapshots = _snapshot_map(sample)
    checks_by_tc = {
        (str(check["terminal_id"]), str(check["config_id"])): check
        for check in notification_report.get("all_checks", [])
    }
    lineage_configs = lineage_report["configs"]
    items: List[Dict[str, Any]] = []
    inactive_items: List[Dict[str, Any]] = []

    for subscription in subscriptions:
        terminal_id = str(subscription["terminal_id"])
        config_id = str(subscription["config_id"])
        key = (terminal_id, config_id)
        lineage_view = lineage_configs.get(config_id, {})
        check = checks_by_tc.get(key, {})
        notification = check.get("notification")
        snapshot = snapshots.get(terminal_id, {})
        actual = _actual_state(snapshot, config_id)
        expected = _expected_state(lineage_view, notification)
        terminal_deliveries = deliveries.get(key, [])
        latest_delivery = terminal_deliveries[-1] if terminal_deliveries else None
        matching_delivery = (
            next((record for record in reversed(terminal_deliveries) if _matches_delivery(record, notification)), None)
            if notification else None
        )
        consistent = _is_consistent(expected, actual)

        result: Dict[str, Any] = {
            "terminal_id": terminal_id,
            "section_id": str(subscription.get("section_id") or ""),
            "config_id": config_id,
            "subscription_alive": bool(subscription.get("alive_at_cutoff")),
            "subscription_status": subscription.get("status"),
            "read_version": check.get("read_version"),
            "expected": expected,
            "actual": actual,
            "notification": notification,
            "latest_delivery": latest_delivery,
            "matching_delivery": matching_delivery,
            "consistent": consistent,
            "attribution": ATTRIBUTION_CONSISTENT if consistent else None,
            "diagnosis": "终端最终生效配置与最近一次裁决通知/谱系当前状态一致。" if consistent else "",
        }

        if not subscription.get("alive_at_cutoff"):
            if not consistent:
                result["attribution"] = ATTRIBUTION_SUBSCRIPTION_INACTIVE
                result["diagnosis"] = (
                    f"订阅状态为 {subscription.get('status')}，不计入当前分发一致性结论；"
                    "该旧读引用由墓碑引用账目与清理安全检查跟踪。"
                )
            inactive_items.append(result)
            continue

        if not consistent:
            classification = _classify_inconsistency(
                lineage_view, notification, expected, actual, latest_delivery, matching_delivery
            )
            result.update(classification)
        else:
            if matching_delivery:
                result["adapter_result"] = matching_delivery.get("adaptation_status")
                result["delivery_status"] = matching_delivery.get("delivery_status")
            elif latest_delivery:
                result["adapter_result"] = latest_delivery.get("adaptation_status")
                result["delivery_status"] = latest_delivery.get("delivery_status")

        items.append(result)

    for notification in notification_report.get("notifications", []):
        key = (notification["terminal_id"], notification["config_id"])
        result = next((item for item in items if (item["terminal_id"], item["config_id"]) == key), None)
        if result:
            notification["delivery_status"] = (result.get("matching_delivery") or {}).get("delivery_status")
            notification["adapter_result"] = (result.get("matching_delivery") or {}).get("adaptation_status")
            notification["reconciliation_attribution"] = result.get("attribution")
            notification["reconciliation_consistent"] = result["consistent"]

    inconsistent = [item for item in items if not item["consistent"]]
    attribution_counts: Dict[str, int] = {}
    for item in inconsistent:
        attribution_counts[item["attribution"]] = attribution_counts.get(item["attribution"], 0) + 1

    return {
        "evaluation_logical_time": lineage_report["evaluation_logical_time"],
        "items": items,
        "inconsistent_items": inconsistent,
        "inactive_items": inactive_items,
        "consistent_count": len(items) - len(inconsistent),
        "inconsistent_count": len(inconsistent),
        "inactive_check_count": len(inactive_items),
        "attribution_counts": attribution_counts,
        "attribution_legend": {
            ATTRIBUTION_VERSION_MISSING: "版本提交缺失或被拒绝，终端引用的版本无法在谱系快照中解析",
            ATTRIBUTION_NOTIFICATION_MISSED: "差异通知已裁决但送达账目缺少匹配记录或未确认目标版本",
            ATTRIBUTION_READ_ADAPTATION_FAILED: "通知已送达确认，但终端读版本/配置适配失败且生效值未切换",
            ATTRIBUTION_CONSISTENT: "谱系当前状态、最近通知与终端生效快照一致",
        },
    }
