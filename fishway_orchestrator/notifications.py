from __future__ import annotations

from typing import Any, Dict, List, Optional

from .common import deterministic_id
from .subscriptions import terminal_read_map


KIND_ADD = "add"
KIND_MODIFY = "modify"
KIND_WITHDRAW = "withdraw"


def _timeline_winner(event: Dict[str, Any]) -> tuple[int, str]:
    return (int(event["logical_time"]), str(event["event_id"]))


def _candidate_view(event: Dict[str, Any], baseline_version: Any) -> Dict[str, Any]:
    if event["type"] == "submit":
        return {
            "transition": "version_submit",
            "event_id": event["event_id"],
            "logical_time": event["logical_time"],
            "version": event["version"],
            "projected_notice": KIND_MODIFY if baseline_version is not None else KIND_ADD,
        }
    return {
        "transition": "withdraw",
        "event_id": event["event_id"],
        "logical_time": event["logical_time"],
        "target_version": event.get("version"),
        "projected_notice": KIND_WITHDRAW,
    }


def evaluate_terminal_config(
    subscription: Dict[str, Any],
    lineage_view: Dict[str, Any],
    read_version: Any,
) -> Dict[str, Any]:
    terminal_id = str(subscription["terminal_id"])
    config_id = str(subscription["config_id"])
    section_id = str(subscription.get("section_id", ""))
    now = int(lineage_view.get("_cutoff", 0))
    accepted_map = lineage_view.get("accepted_version_map", {})
    timeline = [
        event for event in lineage_view.get("lifecycle_timeline", [])
        if int(event["logical_time"]) <= now
    ]
    current = lineage_view.get("current_effective") or {"state": "empty"}

    check: Dict[str, Any] = {
        "terminal_id": terminal_id,
        "section_id": section_id,
        "config_id": config_id,
        "subscription_id": subscription.get("subscription_id"),
        "subscription_alive": bool(subscription.get("alive_at_cutoff")),
        "subscription_status": subscription.get("status"),
        "subscribed_at": subscription.get("subscribed_at"),
        "subscription_expires_at": subscription.get("expires_at"),
        "read_version": read_version,
        "current_state": current.get("state"),
        "current_version": current.get("version"),
        "notification": None,
        "status": "NO_DIFF",
        "issues": [],
    }

    baseline_node: Optional[Dict[str, Any]] = None
    if read_version is not None:
        key = str(read_version)
        if isinstance(read_version, int) and not isinstance(read_version, bool) and key in accepted_map:
            baseline_node = accepted_map[key]
        else:
            check["status"] = "READ_VERSION_NOT_IN_LINEAGE"
            check["issues"].append(
                f"终端读版本 {read_version!r} 无法在 {config_id} 的已接受谱系中解析"
            )
            return check

    if baseline_node is None and current.get("state") == "active":
        winner = {
            "type": "submit",
            "logical_time": current["logical_time"],
            "event_id": current["event_id"],
            "version": current["version"],
        }
        notification = _build_notification(
            subscription, lineage_view, read_version, KIND_ADD, winner,
            reason_code="FIRST_SUBSCRIPTION_ADD",
            basis=(
                f"终端 {terminal_id} 订阅 {config_id} 于逻辑时刻 {subscription.get('subscribed_at')}，"
                f"且无已解析读版本；谱系当前有效版本为 v{current['version']}@{current['logical_time']}，"
                "按首次订阅生成新增通知。"
            ),
            candidates=[],
        )
        check["notification"] = notification
        check["status"] = "NOTIFICATION"
        return check

    if baseline_node is None and current.get("state") == "withdrawn":
        winner = timeline[-1] if timeline else None
        if winner is None or winner["type"] != "withdraw":
            check["status"] = "LINEAGE_STATE_INCONSISTENT"
            check["issues"].append("谱系状态为撤回但缺少撤回时间线事件")
            return check
        notification = _build_notification(
            subscription, lineage_view, None, KIND_WITHDRAW, winner,
            reason_code="SUBSCRIPTION_AFTER_WITHDRAWAL",
            basis=(
                f"终端 {terminal_id} 订阅时，{config_id} 已由撤回事件 {winner['event_id']}"
                f"@{winner['logical_time']} 撤回；按当前谱系状态生成撤回通知。"
            ),
            candidates=[],
        )
        check["notification"] = notification
        check["status"] = "NOTIFICATION"
        return check

    boundary_time = int(baseline_node["logical_time"]) if baseline_node else -1
    candidates = [event for event in timeline if int(event["logical_time"]) > boundary_time]
    submit_candidates = [event for event in candidates if event["type"] == "submit"]
    withdraw_candidates = [event for event in candidates if event["type"] == "withdraw"]

    if not candidates:
        if current.get("state") == "active" and read_version == current.get("version"):
            check["status"] = "UP_TO_DATE"
        elif current.get("state") == "withdrawn":
            winner = timeline[-1]
            notification = _build_notification(
                subscription, lineage_view, read_version, KIND_WITHDRAW, winner,
                reason_code="WITHDRAW_ONLY",
                basis=f"读版本 v{read_version} 之后配置被 {winner['event_id']}@{winner['logical_time']} 撤回。",
                candidates=candidates,
            )
            check["notification"] = notification
            check["status"] = "NOTIFICATION"
        else:
            check["status"] = "UP_TO_DATE"
        return check

    latest_withdraw = max(withdraw_candidates, key=_timeline_winner) if withdraw_candidates else None
    latest_submit = max(submit_candidates, key=_timeline_winner) if submit_candidates else None

    if latest_withdraw is not None and latest_submit is not None:
        withdraw_order = _timeline_winner(latest_withdraw)
        submit_order = _timeline_winner(latest_submit)
        if submit_order > withdraw_order:
            winner = latest_submit
            kind = KIND_MODIFY if baseline_node is not None else KIND_ADD
            reason_code = "WITHDRAW_THEN_RESUBMIT_WINS"
            basis = (
                f"终端读版本 v{read_version}@{boundary_time} 之后同时命中撤回 "
                f"{latest_withdraw['event_id']}@{latest_withdraw['logical_time']} 与恢复提交 "
                f"{latest_submit['event_id']}@{latest_submit['logical_time']}；"
                f"因提交逻辑时刻 {latest_submit['logical_time']} 晚于撤回时刻 "
                f"{latest_withdraw['logical_time']}，按逻辑时刻先后裁决，最终应收到 {kind} 通知 "
                f"至 v{latest_submit['version']}，撤回被后续恢复覆盖。"
            )
        else:
            winner = latest_withdraw
            kind = KIND_WITHDRAW
            reason_code = "WITHDRAW_AFTER_RESUBMIT_WINS"
            basis = (
                f"终端读版本 v{read_version}@{boundary_time} 之后同时命中新版本提交 "
                f"{latest_submit['event_id']}@{latest_submit['logical_time']} 与撤回 "
                f"{latest_withdraw['event_id']}@{latest_withdraw['logical_time']}；"
                f"因撤回逻辑时刻 {latest_withdraw['logical_time']} 不早于提交时刻 "
                f"{latest_submit['logical_time']}，按逻辑时刻先后裁决，最终应收到撤回通知。"
            )
    elif latest_withdraw is not None:
        winner = latest_withdraw
        kind = KIND_WITHDRAW
        reason_code = "WITHDRAW_ONLY"
        basis = (
            f"终端读版本 v{read_version}@{boundary_time} 之后仅出现撤回事件 "
            f"{winner['event_id']}@{winner['logical_time']}，应收到撤回通知。"
        )
    else:
        winner = latest_submit
        kind = KIND_MODIFY if baseline_node is not None else KIND_ADD
        reason_code = "VERSION_UPDATE"
        basis = (
            f"终端读版本 v{read_version}@{boundary_time} 之后存在新版本提交 "
            f"{winner['event_id']}@{winner['logical_time']}，应收到修改通知至 v{winner['version']}。"
        )

    notification = _build_notification(
        subscription, lineage_view, read_version, kind, winner,
        reason_code=reason_code, basis=basis, candidates=candidates,
    )
    check["notification"] = notification
    check["status"] = "NOTIFICATION"
    return check


def _build_notification(
    subscription: Dict[str, Any],
    lineage_view: Dict[str, Any],
    read_version: Any,
    kind: str,
    winner: Dict[str, Any],
    reason_code: str,
    basis: str,
    candidates: List[Dict[str, Any]],
) -> Dict[str, Any]:
    config_id = str(subscription["config_id"])
    terminal_id = str(subscription["terminal_id"])
    is_submit = winner["type"] == "submit"
    target_version = int(winner["version"]) if is_submit and winner.get("version") is not None else None
    target_node = lineage_view.get("accepted_version_map", {}).get(str(target_version)) if target_version is not None else None
    winner_event_id = str(winner["event_id"])
    notification_id = deterministic_id("NTF", terminal_id, config_id, winner_event_id)

    withdrawal_record = None
    if kind == KIND_WITHDRAW:
        withdrawal_record = next(
            (item for item in lineage_view.get("withdrawals", []) if item.get("event_id") == winner_event_id),
            None,
        )

    return {
        "notification_id": notification_id,
        "section_id": str(subscription.get("section_id", "")),
        "terminal_id": terminal_id,
        "config_id": config_id,
        "kind": kind,
        "from_version": read_version,
        "to_version": target_version,
        "decision_event_id": winner_event_id,
        "decision_logical_time": int(winner["logical_time"]),
        "decision_basis_code": reason_code,
        "decision_basis": basis,
        "candidate_transitions": [_candidate_view(event, read_version) for event in candidates],
        "target_value": target_node.get("value") if target_node else None,
        "withdrawal_event_id": winner_event_id if kind == KIND_WITHDRAW else None,
        "withdrawal_reason": withdrawal_record.get("reason") if withdrawal_record else None,
        "subscription_id": subscription.get("subscription_id"),
        "subscription_alive": bool(subscription.get("alive_at_cutoff")),
        "subscription_subscribed_at": subscription.get("subscribed_at"),
        "subscription_expires_at": subscription.get("expires_at"),
        "adapter_result": None,
        "delivery_status": None,
    }


def compute_notifications(
    sample: Dict[str, Any],
    lineage_report: Dict[str, Any],
    subscriptions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    now = int(lineage_report["evaluation_logical_time"])
    read_map = terminal_read_map(sample)
    lineage_configs = lineage_report["configs"]
    all_checks: List[Dict[str, Any]] = []

    for subscription in subscriptions:
        config_id = str(subscription["config_id"])
        lineage_view = dict(lineage_configs.get(config_id, {}))
        lineage_view["_cutoff"] = now
        read_version = read_map.get(str(subscription["terminal_id"]), {}).get(config_id)
        check = evaluate_terminal_config(subscription, lineage_view, read_version)
        all_checks.append(check)

    notifications = [
        check["notification"]
        for check in all_checks
        if check.get("notification") is not None and check["notification"].get("subscription_alive")
    ]
    notifications.sort(key=lambda item: (
        item["section_id"], item["terminal_id"], item["config_id"], item["decision_logical_time"]
    ))

    groups = {
        KIND_ADD: [],
        KIND_MODIFY: [],
        KIND_WITHDRAW: [],
    }
    for notification in notifications:
        groups[notification["kind"]].append(notification)

    up_to_date = [
        {
            "terminal_id": check["terminal_id"],
            "section_id": check["section_id"],
            "config_id": check["config_id"],
            "read_version": check["read_version"],
            "current_version": check["current_version"],
            "current_state": check["current_state"],
            "subscription_alive": check["subscription_alive"],
        }
        for check in all_checks
        if check["status"] == "UP_TO_DATE" and check["subscription_alive"]
    ]
    issues = [
        {
            "terminal_id": check["terminal_id"],
            "section_id": check["section_id"],
            "config_id": check["config_id"],
            "status": check["status"],
            "issues": check["issues"],
        }
        for check in all_checks
        if check["status"] not in {"NOTIFICATION", "UP_TO_DATE"}
    ]
    inactive_checks = [
        {
            "terminal_id": check["terminal_id"],
            "section_id": check["section_id"],
            "config_id": check["config_id"],
            "subscription_status": check["subscription_status"],
            "alive_at_cutoff": check["subscription_alive"],
            "read_version": check["read_version"],
            "current_state": check["current_state"],
            "current_version": check["current_version"],
            "notification": check["notification"],
            "status": check["status"],
        }
        for check in all_checks
        if not check["subscription_alive"]
    ]

    return {
        "evaluation_logical_time": now,
        "notifications": notifications,
        "groups": groups,
        "up_to_date": up_to_date,
        "issues": issues,
        "inactive_checks": inactive_checks,
        "all_checks": all_checks,
        "summary": {
            "notification_count": len(notifications),
            "add_count": len(groups[KIND_ADD]),
            "modify_count": len(groups[KIND_MODIFY]),
            "withdraw_count": len(groups[KIND_WITHDRAW]),
            "up_to_date_count": len(up_to_date),
            "issue_count": len(issues),
            "inactive_check_count": len(inactive_checks),
        },
    }
