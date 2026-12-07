from __future__ import annotations

from typing import Any, Dict, List, Optional


ATTRIBUTION_TEXT = {
    "CONSISTENT": "一致",
    "VERSION_SUBMISSION_MISSING": "版本提交缺失/被拒绝",
    "NOTIFICATION_MISSED": "通知遗漏或未达",
    "READ_VERSION_ADAPTATION_FAILED": "终端读版本适配失败",
    "SUBSCRIPTION_INACTIVE": "订阅已失效/退订",
    "UNRESOLVED_RECONCILIATION": "归因未决",
}


def _result_map(reconciliation: Dict[str, Any]) -> Dict[tuple[str, str], Dict[str, Any]]:
    result: Dict[tuple[str, str], Dict[str, Any]] = {}
    for item in reconciliation.get("items", []) + reconciliation.get("inactive_items", []):
        result[(str(item["terminal_id"]), str(item["config_id"]))] = item
    return result


def _delivery_summary(result: Optional[Dict[str, Any]]) -> str:
    if not result:
        return "无核验记录"
    matching = result.get("matching_delivery")
    latest = result.get("latest_delivery")
    delivery = matching or latest
    if not delivery:
        return "无送达记录"
    adaptation = delivery.get("adaptation_status") or "-"
    ack = delivery.get("ack_version") or delivery.get("ack_event_id") or "-"
    return f"{delivery.get('delivery_id')} / {delivery.get('delivery_status')} / ack={ack} / 适配={adaptation}"


def attribution_label(code: Optional[str]) -> str:
    if not code:
        return "-"
    text = ATTRIBUTION_TEXT.get(code, code)
    if code in ATTRIBUTION_TEXT and code not in {"CONSISTENT"}:
        return f"{text} `{code}`"
    return text


def build_diagnostic_report(
    sample: Dict[str, Any],
    lineage_report: Dict[str, Any],
    notification_report: Dict[str, Any],
    tombstone_report: Dict[str, Any],
    reconciliation: Dict[str, Any],
    subscriptions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    result_map = _result_map(reconciliation)
    checks_map = {
        (str(check["terminal_id"]), str(check["config_id"])): check
        for check in notification_report.get("all_checks", [])
    }
    subscriptions_by_terminal: Dict[str, List[Dict[str, Any]]] = {}
    for subscription in subscriptions:
        subscriptions_by_terminal.setdefault(str(subscription["terminal_id"]), []).append(subscription)

    tombstones_by_config: Dict[str, List[Dict[str, Any]]] = {}
    for tombstone in tombstone_report.get("tombstones", []):
        tombstones_by_config.setdefault(str(tombstone["config_id"]), []).append(tombstone)

    sections_view: List[Dict[str, Any]] = []
    for section in sample.get("sections", []):
        section_id = str(section["section_id"])
        section_configs = [
            config for config in sample.get("configs", [])
            if str(config.get("section_id")) == section_id
        ]
        config_views = []
        for config in section_configs:
            config_id = str(config["config_id"])
            lineage_view = lineage_report["configs"].get(config_id, {})
            config_views.append({
                "config": config,
                "lineage": lineage_view,
                "tombstones": tombstones_by_config.get(config_id, []),
            })

        terminal_views = []
        for terminal in sample.get("terminals", []):
            if str(terminal.get("section_id")) != section_id:
                continue
            terminal_id = str(terminal["terminal_id"])
            terminal_result = []
            for config in section_configs:
                config_id = str(config["config_id"])
                result = result_map.get((terminal_id, config_id))
                check = checks_map.get((terminal_id, config_id))
                terminal_result.append({
                    "config_id": config_id,
                    "read_version": (terminal.get("read_versions") or {}).get(config_id),
                    "subscription": next(
                        (sub for sub in subscriptions_by_terminal.get(terminal_id, [])
                         if str(sub["config_id"]) == config_id),
                        None,
                    ),
                    "notification": (check or {}).get("notification"),
                    "check_status": (check or {}).get("status"),
                    "reconciliation": result,
                })
            terminal_views.append({
                "terminal": terminal,
                "configurations": terminal_result,
                "snapshot": next(
                    (item for item in sample.get("terminal_snapshots", [])
                     if str(item.get("terminal_id")) == terminal_id),
                    None,
                ),
            })

        section_notifications = [
            notification for notification in notification_report.get("notifications", [])
            if str(notification.get("section_id")) == section_id
        ]
        section_tombstones = [
            tombstone for tombstone in tombstone_report.get("tombstones", [])
            if str(tombstone.get("section_id")) == section_id
        ]
        section_inconsistent = [
            item for item in reconciliation.get("items", [])
            if str(item.get("section_id")) == section_id and not item.get("consistent")
        ]
        sections_view.append({
            "section": section,
            "configurations": config_views,
            "terminals": terminal_views,
            "notifications": section_notifications,
            "tombstones": section_tombstones,
            "inconsistent_items": section_inconsistent,
        })

    return {
        "evaluation_logical_time": lineage_report["evaluation_logical_time"],
        "summary": {
            "section_count": len(sections_view),
            "notification_count": notification_report["summary"]["notification_count"],
            "inconsistent_count": reconciliation["inconsistent_count"],
            "tombstone_count": tombstone_report["summary"]["tombstone_count"],
            "cleaned_count": tombstone_report["summary"]["cleaned_count"],
            "protected_count": tombstone_report["summary"]["protected_count"],
            "delayed_count": tombstone_report["summary"]["delayed_count"],
        },
        "sections": sections_view,
    }


def _version_text(lineage_view: Dict[str, Any]) -> str:
    current = lineage_view.get("current_effective") or {}
    if current.get("state") == "active":
        chain = "→".join(str(version) for version in current.get("inheritance_chain", [])) or "-"
        return f"当前有效 v{current.get('version')}@{current.get('logical_time')}，来源 v{current.get('source_version')}，沿用链 {chain}"
    if current.get("state") == "withdrawn":
        return (
            f"当前已撤回：{current.get('withdrawal_event_id')}@{current.get('withdrawn_at')}，"
            f"撤回目标 v{current.get('withdrawn_version')}，最后已接受 v{current.get('last_accepted_version')}"
        )
    return "暂无有效状态"


def render_section_markdown(section_view: Dict[str, Any]) -> str:
    section = section_view["section"]
    lines: List[str] = [
        f"## 断面 {section['section_id']} · {section['name']}",
        f"河流：{section.get('river', '-')}；逻辑核算时刻：{section_view.get('_now', '')}",
        "",
        "### 版本谱系",
    ]
    for config_view in section_view["configurations"]:
        config = config_view["config"]
        lineage_view = config_view["lineage"]
        lines.append(f"- `{config['config_id']}`（{config.get('display_name')}，单位 {config.get('unit') or '-'}）：{_version_text(lineage_view)}")
        for node in lineage_view.get("accepted_versions", []):
            chain = "→".join(str(version) for version in node.get("inheritance_chain", []))
            lines.append(
                f"  - v{node['version']} @{node['logical_time']} `{node['event_id']}` "
                f"parent={node.get('parent_version') or 'ROOT'} chain=[{chain}] value={node.get('value')}"
            )
        for rejection in lineage_view.get("rejections", []):
            lines.append(f"  - 拒绝 `{rejection.get('event_id')}`：`{rejection.get('code')}`；{rejection.get('reason')}")
        for tombstone in config_view.get("tombstones", []):
            lines.append(
                f"  - 墓碑 `{tombstone['tombstone_id']}`：{tombstone['status']} / {tombstone['decision_code']}，"
                f"存活引用 {tombstone['live_ref_count']}，残留引用 {tombstone['residual_reference_count']}"
            )

    lines.extend(["", "### 差异通知与适配结果"])
    if not section_view["notifications"]:
        lines.append("- 本断面当前存活订阅没有待下发差异通知。")
    else:
        lines.append("| 终端 | 配置 | 类型 | 版本差异 | 裁决依据 | 送达与适配 | 核验 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for notification in section_view["notifications"]:
            from_version = notification.get("from_version")
            to_version = notification.get("to_version")
            from_text = f"v{from_version}" if from_version is not None else "∅（无读版本）"
            to_text = f"v{to_version}" if to_version is not None else "撤回事件"
            version_diff = f"{from_text} → {to_text}"
            delivery_text = f"{notification.get('delivery_status') or '未匹配'} / {notification.get('adapter_result') or '-'}"
            attribution = notification.get("reconciliation_attribution")
            lines.append(
                f"| {notification['terminal_id']} | `{notification['config_id']}` | {notification['kind']} | "
                f"{version_diff} | {notification.get('decision_basis_code')} | {delivery_text} | {attribution_label(attribution)} |"
            )
            lines.append(f"| | | | | 依据：{notification.get('decision_basis')} | | |")

    lines.extend(["", "### 终端订阅、读版本与生效快照"])
    lines.append("| 终端 | 订阅状态/有效期 | 读版本 | 快照生效 | 适配错误 | 诊断 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for terminal_view in section_view["terminals"]:
        terminal = terminal_view["terminal"]
        snapshot = terminal_view.get("snapshot") or {}
        for configuration in terminal_view["configurations"]:
            subscription = configuration.get("subscription") or {}
            reconciliation = configuration.get("reconciliation") or {}
            config_id = configuration["config_id"]
            effective_version = (snapshot.get("effective_versions") or {}).get(config_id)
            effective_state = (snapshot.get("effective_states") or {}).get(config_id)
            error = (snapshot.get("adaptation_errors") or {}).get(config_id) or "-"
            subscription_text = (
                f"{subscription.get('status') or '无声明'} / exp={subscription.get('expires_at') or '-'}"
            )
            attribution = reconciliation.get("attribution") or configuration.get("check_status")
            diagnosis = reconciliation.get("diagnosis") or "无核验结果"
            read_version = configuration.get("read_version")
            read_text = f"v{read_version}" if read_version is not None else "∅"
            lines.append(
                f"| {terminal['terminal_id']} | {subscription_text} | {read_text} | "
                f"{effective_state}:{effective_version if effective_version is not None else '∅'} | {error} | "
                f"{attribution_label(attribution)}：{diagnosis} |"
            )

    lines.extend(["", "### 墓碑保护与清理依据"])
    if not section_view["tombstones"]:
        lines.append("- 本断面没有撤回墓碑。")
    for tombstone in section_view["tombstones"]:
        lines.append(
            f"- `{tombstone['tombstone_id']}` @{tombstone['withdrawn_at']} 状态 **{tombstone['status']}**"
            f"（{tombstone['decision_code']}）；引用计数 {tombstone['live_ref_count']}，窗口已过={tombstone['window_elapsed']}，替代完备={tombstone['alternative_ok']}"
        )
        for reason in tombstone.get("protection_reasons", []):
            lines.append(f"  - 保护依据：{reason.get('basis')}")
        for reason in tombstone.get("delay_reasons", []):
            lines.append(f"  - 延迟依据：{reason.get('basis')}")
        for ref in tombstone.get("residual_references", []):
            alternative = ref.get("alternative")
            alt_text = f"替代 v{alternative['version']} `{alternative['event_id']}`" if alternative else "无替代"
            lines.append(
                f"  - 读引用：{ref['terminal_id']} 读取 v{ref['read_version']}，"
                f"订阅={ref['subscription_status']}，计入={ref['counted_in_refcount']}，{alt_text}"
            )
        if tombstone.get("cleanup"):
            cleanup = tombstone["cleanup"]
            lines.append(f"  - 已清理：逻辑时刻 {cleanup['cleaned_at_logical_time']}；{cleanup['residual_reference_note']}")

    return "\n".join(lines)


def render_diagnostic_markdown(report: Dict[str, Any], section_id: Optional[str] = None) -> str:
    sections = report["sections"]
    if section_id:
        sections = [item for item in sections if str(item["section"]["section_id"]) == str(section_id)]
        if not sections:
            raise ValueError(f"未找到断面 {section_id}")
    header = [
        "# 鱼道配置订阅分发诊断视图",
        f"核算逻辑时刻：{report['evaluation_logical_time']}",
        f"断面数：{report['summary']['section_count']}；待发通知：{report['summary']['notification_count']}；"
        f"不一致：{report['summary']['inconsistent_count']}；墓碑：{report['summary']['tombstone_count']}"
        f"（保护 {report['summary']['protected_count']}、清理 {report['summary']['cleaned_count']}、延迟 {report['summary']['delayed_count']}）",
        "",
    ]
    rendered = []
    for section_view in sections:
        section_view["_now"] = report["evaluation_logical_time"]
        rendered.append(render_section_markdown(section_view))
    return "\n\n".join(header + rendered) + "\n"
