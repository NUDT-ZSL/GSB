"""输入装载与校验：把 JSON/JSONL 样本解析为领域对象。

结构性错误（缺字段、坏 JSON、未知班组、重复 ID 等）抛 ``KernelError``
并带整数错误码；业务性拒绝（未知机位、未知事件类型、未知航班）
写入 ``Scenario.rejections``，携带原因码与来源行号。
"""

from __future__ import annotations

import copy
import os
from typing import Any

from .errors import ERR_VALIDATION, KernelError
from .io_utils import _line_of_key, discover_inputs, load_json_object, load_records, read_text
from .model import (
    AppConfig,
    Catalog,
    Event,
    EventTypeSpec,
    Receipt,
    Rejection,
    Rule,
    Scenario,
    SubscriptionChange,
    TeamConfig,
)

KNOWN_CHANGE_ACTIONS = {
    "ADD_RULE",
    "UPDATE_RULE",
    "DISABLE_RULE",
    "ENABLE_RULE",
    "REPLACE_RULES",
}


def _as_int(value: Any, what: str, path: str, line: int) -> int:
    if isinstance(value, bool):
        raise KernelError(ERR_VALIDATION, f"{path}:{line} {what} 必须是整数，得到布尔值")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and float(value).is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    raise KernelError(ERR_VALIDATION, f"{path}:{line} {what} 必须是整数，得到 {value!r}")


def _as_str_list(value: Any, field: str, path: str, line: int) -> list[str]:
    if isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value):
        return [v.strip() for v in value]
    if isinstance(value, str) and value.strip():
        return [part.strip() for part in value.split(",") if part.strip()]
    raise KernelError(ERR_VALIDATION, f"{path}:{line} 字段 {field} 必须是非空字符串列表")


def parse_config(raw: dict[str, Any]) -> AppConfig:
    urgency_raw = raw.get("urgency", {}) or {}
    return AppConfig(
        seed=int(raw.get("seed", 20261206)),
        window_origin=_as_int(raw.get("window_origin", 360), "window_origin", "config", 1),
        cadence_minutes=_as_int(raw.get("cadence_minutes", 15), "cadence_minutes", "config", 1),
        horizon_time=_as_int(raw.get("horizon_time", 540), "horizon_time", "config", 1),
        ack_timeout_minutes=_as_int(
            raw.get("ack_timeout_minutes", 20), "ack_timeout_minutes", "config", 1
        ),
        resend_max=_as_int(raw.get("resend_max", 1), "resend_max", "config", 1),
        approach_window_minutes=_as_int(
            urgency_raw.get("approach_window_minutes", 120),
            "approach_window_minutes",
            "config.urgency",
            1,
        ),
        urgency_boost=float(urgency_raw.get("urgency_boost", 2.0)),
    )


def parse_catalog(raw: dict[str, Any], path: str) -> Catalog:
    types_raw = raw.get("event_types")
    if not isinstance(types_raw, dict) or not types_raw:
        raise KernelError(ERR_VALIDATION, f"{path} 缺少非空 event_types 清册")
    event_types: dict[str, EventTypeSpec] = {}
    for code, spec_raw in types_raw.items():
        if not isinstance(spec_raw, dict):
            raise KernelError(ERR_VALIDATION, f"{path} event_types.{code} 必须是对象")
        try:
            base_weight = float(spec_raw.get("base_weight", 10.0))
            priority = int(spec_raw.get("priority", 1))
        except (TypeError, ValueError) as exc:
            raise KernelError(ERR_VALIDATION, f"{path} event_types.{code} 权重/优先级非法") from exc
        if base_weight <= 0:
            raise KernelError(ERR_VALIDATION, f"{path} event_types.{code} base_weight 必须为正数")
        if not 1 <= priority <= 4:
            raise KernelError(ERR_VALIDATION, f"{path} event_types.{code} priority 必须在 1..4")
        event_types[code] = EventTypeSpec(
            type_code=code,
            name=str(spec_raw.get("name", code)),
            base_weight=base_weight,
            priority=priority,
            preempt=bool(spec_raw.get("preempt", priority >= 4)),
        )
    stands = raw.get("stands")
    if not isinstance(stands, list) or not all(isinstance(s, str) for s in stands):
        raise KernelError(ERR_VALIDATION, f"{path} stands 必须是字符串列表")
    flights_raw = raw.get("flights", {}) or {}
    if not isinstance(flights_raw, dict):
        raise KernelError(ERR_VALIDATION, f"{path} flights 必须是对象")
    flights: dict[str, dict[str, Any]] = {}
    for flight_id, info in flights_raw.items():
        if not isinstance(info, dict):
            raise KernelError(ERR_VALIDATION, f"{path} flights.{flight_id} 必须是对象")
        if "release_time" not in info:
            raise KernelError(ERR_VALIDATION, f"{path} flights.{flight_id} 缺少 release_time")
        info = dict(info)
        info["release_time"] = _as_int(info["release_time"], "release_time", path, 1)
        flights[str(flight_id)] = info
    return Catalog(event_types=event_types, stands=list(stands), flights=flights)


def parse_teams(raw: Any, path: str) -> dict[str, TeamConfig]:
    if isinstance(raw, dict) and "teams" in raw and isinstance(raw["teams"], list):
        raw = raw["teams"]
    teams: dict[str, TeamConfig] = {}
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = [dict(value, team_id=key) for key, value in raw.items() if isinstance(value, dict)]
    else:
        raise KernelError(ERR_VALIDATION, f"{path} teams 必须是列表或对象")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise KernelError(ERR_VALIDATION, f"{path} teams[{index}] 必须是对象")
        team_id = item.get("team_id") or item.get("id")
        if not isinstance(team_id, str) or not team_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path} teams[{index}] 缺少 team_id")
        team_id = team_id.strip()
        capacity = _as_int(item.get("capacity"), "capacity", path, 1)
        if capacity <= 0:
            raise KernelError(ERR_VALIDATION, f"{path} 班组 {team_id} capacity 必须为正整数")
        ack_timeout = item.get("ack_timeout_minutes")
        ack_timeout_value = (
            _as_int(ack_timeout, "ack_timeout_minutes", path, 1) if ack_timeout is not None else None
        )
        if ack_timeout_value is not None and ack_timeout_value <= 0:
            raise KernelError(ERR_VALIDATION, f"{path} 班组 {team_id} ack_timeout_minutes 必须为正整数")
        if team_id in teams:
            raise KernelError(ERR_VALIDATION, f"{path} 班组ID重复: {team_id}")
        teams[team_id] = TeamConfig(
            team_id=team_id,
            name=str(item.get("name", team_id)),
            capacity=capacity,
            ack_timeout_minutes=ack_timeout_value,
        )
    if not teams:
        raise KernelError(ERR_VALIDATION, f"{path} 至少需要一个班组配置")
    return teams


def parse_rule_dict(
    raw: dict[str, Any],
    source_file: str,
    line: int,
    teams: dict[str, TeamConfig],
    expected_team: str | None = None,
) -> Rule:
    rule_id = raw.get("rule_id") or raw.get("id")
    team_id = raw.get("team_id") or expected_team
    if not isinstance(rule_id, str) or not rule_id.strip():
        raise KernelError(ERR_VALIDATION, f"{source_file}:{line} 订阅规则缺少 rule_id")
    if not isinstance(team_id, str) or not team_id.strip():
        raise KernelError(ERR_VALIDATION, f"{source_file}:{line} 规则 {rule_id} 缺少 team_id")
    rule_id = rule_id.strip()
    team_id = team_id.strip()
    if team_id not in teams:
        raise KernelError(
            ERR_VALIDATION,
            f"{source_file}:{line} 规则 {rule_id} 引用了未知班组 {team_id}",
        )
    if expected_team and team_id != expected_team:
        raise KernelError(
            ERR_VALIDATION,
            f"{source_file}:{line} 变更目标班组 {expected_team} 与规则班组 {team_id} 不一致",
        )
    min_priority = _as_int(raw.get("min_priority", 1), "min_priority", source_file, line)
    if not 1 <= min_priority <= 4:
        raise KernelError(ERR_VALIDATION, f"{source_file}:{line} 规则 {rule_id} min_priority 必须在 1..4")
    stands = _as_str_list(raw.get("stands", []), "stands", source_file, line)
    event_types = _as_str_list(raw.get("event_types", []), "event_types", source_file, line)
    return Rule(
        rule_id=rule_id,
        team_id=team_id,
        stands=stands,
        event_types=event_types,
        min_priority=min_priority,
        enabled=bool(raw.get("enabled", True)),
        source_file=source_file,
        source_line=line,
    )


def _parse_events(
    records: list[dict[str, Any]], catalog: Catalog
) -> tuple[list[Event], list[Rejection]]:
    events: list[Event] = []
    rejections: list[Rejection] = []
    seen_ids: set[str] = set()
    for raw in records:
        path = str(raw.get("_source_file", "events"))
        line = int(raw.get("_source_line", 1))
        event_id = raw.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 事件缺少 event_id")
        event_id = event_id.strip()
        if event_id in seen_ids:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 事件ID重复: {event_id}")
        seen_ids.add(event_id)

        def reject(code: str, reason: str) -> None:
            rejections.append(
                Rejection(
                    event_id=event_id,
                    source_file=path,
                    source_line=line,
                    reason_code=code,
                    reason=reason,
                    raw={k: v for k, v in raw.items() if not k.startswith("_")},
                )
            )

        event_type = raw.get("event_type")
        if not isinstance(event_type, str) or event_type not in catalog.event_types:
            known = ", ".join(sorted(catalog.event_types))
            reject(
                "UNKNOWN_EVENT_TYPE",
                f"事件类型 {event_type!r} 不在清册中（清册: {known}）",
            )
            continue
        stand = raw.get("stand")
        if not isinstance(stand, str) or stand not in catalog.stands:
            reject(
                "UNKNOWN_STAND",
                f"机位 {stand!r} 不在已知机位清单 {catalog.stands} 中",
            )
            continue
        flight_id = raw.get("flight_id")
        if not isinstance(flight_id, str) or not flight_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 事件 {event_id} 缺少 flight_id")
        flight_id = flight_id.strip()
        occur_time = _as_int(raw.get("occur_time"), "occur_time", path, line)
        release_time = None
        if raw.get("release_time") is not None:
            release_time = _as_int(raw["release_time"], "release_time", path, line)
        else:
            release_time = catalog.release_time(flight_id)
        if release_time is None:
            reject(
                "UNKNOWN_FLIGHT",
                f"关联航班 {flight_id} 无放行时刻记录，无法计算紧急度",
            )
            continue
        report_team = raw.get("report_team")
        if report_team is not None and not isinstance(report_team, str):
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 事件 {event_id} report_team 必须是字符串")
        events.append(
            Event(
                event_id=event_id,
                flight_id=flight_id,
                stand=stand,
                event_type=event_type,
                occur_time=occur_time,
                report_team=report_team,
                source_file=path,
                source_line=line,
                release_time=release_time,
            )
        )
    return events, rejections


def _parse_receipts(records: list[dict[str, Any]], teams: dict[str, TeamConfig]) -> list[Receipt]:
    receipts: list[Receipt] = []
    seen: set[str] = set()
    for raw in records:
        path = str(raw.get("_source_file", "receipts"))
        line = int(raw.get("_source_line", 1))
        receipt_id = raw.get("receipt_id")
        team_id = raw.get("team_id")
        event_id = raw.get("event_id")
        if not isinstance(receipt_id, str) or not receipt_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 回执缺少 receipt_id")
        if receipt_id in seen:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 回执ID重复: {receipt_id}")
        seen.add(receipt_id)
        if not isinstance(team_id, str) or team_id not in teams:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 回执 {receipt_id} 引用未知班组 {team_id!r}")
        if not isinstance(event_id, str) or not event_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 回执 {receipt_id} 缺少 event_id")
        ack_time = _as_int(raw.get("ack_time"), "ack_time", path, line)
        receipts.append(
            Receipt(
                receipt_id=receipt_id.strip(),
                team_id=team_id.strip(),
                event_id=event_id.strip(),
                ack_time=ack_time,
                source_file=path,
                source_line=line,
            )
        )
    return receipts


def _parse_changes(
    records: list[dict[str, Any]], teams: dict[str, TeamConfig]
) -> list[SubscriptionChange]:
    changes: list[SubscriptionChange] = []
    seen: set[str] = set()
    for raw in records:
        path = str(raw.get("_source_file", "changes"))
        line = int(raw.get("_source_line", 1))
        change_id = raw.get("change_id")
        team_id = raw.get("team_id")
        action = raw.get("action")
        if not isinstance(change_id, str) or not change_id.strip():
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 订阅变更缺少 change_id")
        if change_id in seen:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 变更ID重复: {change_id}")
        seen.add(change_id)
        if not isinstance(team_id, str) or team_id not in teams:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 变更 {change_id} 引用未知班组 {team_id!r}")
        if action not in KNOWN_CHANGE_ACTIONS:
            raise KernelError(
                ERR_VALIDATION,
                f"{path}:{line} 变更 {change_id} action={action!r} 非法，"
                f"支持 {sorted(KNOWN_CHANGE_ACTIONS)}",
            )
        change_time = _as_int(raw.get("change_time"), "change_time", path, line)
        rule = None
        rules: list[Rule] = []
        rule_id = raw.get("rule_id")
        if "rule" in raw and isinstance(raw["rule"], dict):
            rule = parse_rule_dict(raw["rule"], path, line, teams, expected_team=team_id)
            if rule_id is None:
                rule_id = rule.rule_id
        if "rules" in raw and isinstance(raw["rules"], list):
            rules = [
                parse_rule_dict(item, path, line, teams, expected_team=team_id)
                for item in raw["rules"]
                if isinstance(item, dict)
            ]
            if len(rules) != len(raw["rules"]):
                raise KernelError(ERR_VALIDATION, f"{path}:{line} 变更 {change_id} rules 含非法条目")
        if action in {"ADD_RULE", "UPDATE_RULE"} and rule is None:
            # 允许变更记录本身就是一条规则（扁平结构）
            rule = parse_rule_dict(raw, path, line, teams, expected_team=team_id)
            rule_id = rule.rule_id
        if action in {"DISABLE_RULE", "ENABLE_RULE"} and not isinstance(rule_id, str):
            raise KernelError(ERR_VALIDATION, f"{path}:{line} 变更 {change_id} 需要 rule_id")
        if action == "REPLACE_RULES" and not rules:
            raise KernelError(ERR_VALIDATION, f"{path}:{line} REPLACE_RULES 变更 {change_id} 需要 rules 列表")
        changes.append(
            SubscriptionChange(
                change_id=change_id.strip(),
                change_time=change_time,
                team_id=team_id.strip(),
                action=action,
                source_file=path,
                source_line=line,
                rule=rule,
                rules=rules,
                rule_id=(rule_id.strip() if isinstance(rule_id, str) else rule_id),
                note=str(raw.get("note", "") or ""),
            )
        )
    return changes


def _annotate_inline_records(payload: dict[str, Any], scenario_path: str) -> dict[str, list[dict[str, Any]]]:
    """为单一 scenario.json 中的内嵌记录补充来源文件与行号。"""
    text = read_text(scenario_path)
    out: dict[str, list[dict[str, Any]]] = {}
    role_fields = {
        "subscriptions": "rule_id",
        "events": "event_id",
        "receipts": "receipt_id",
        "subscription_changes": "change_id",
        "changes": "change_id",
    }
    for role, key_field in role_fields.items():
        records = payload.get(role)
        if records is None:
            continue
        if not isinstance(records, list):
            raise KernelError(ERR_VALIDATION, f"{scenario_path} 字段 {role} 必须是列表")
        annotated = []
        for record in records:
            if not isinstance(record, dict):
                raise KernelError(ERR_VALIDATION, f"{scenario_path} {role} 含非对象记录")
            item = dict(record)
            item["_source_file"] = scenario_path
            item["_source_line"] = _line_of_key(text, key_field, item.get(key_field))
            annotated.append(item)
        out[role] = annotated
    return out


def load_scenario(
    input_dir: str | None = None,
    scenario_file: str | None = None,
    overrides: dict[str, str | None] | None = None,
) -> Scenario:
    """加载完整场景。``overrides`` 可显式指定各角色文件路径。"""
    overrides = overrides or {}
    input_paths: dict[str, str] = {}

    if scenario_file:
        scenario_file = os.path.abspath(scenario_file)
        payload = load_json_object(scenario_file)
        inline = _annotate_inline_records(payload, scenario_file)
        config_raw = payload.get("config", {}) or {}
        catalog_raw = payload.get("catalog", payload.get("event_catalog", {})) or {}
        teams_raw = payload.get("teams", [])
        rule_records = inline.get("subscriptions", [])
        event_records = inline.get("events", [])
        receipt_records = inline.get("receipts", [])
        change_records = inline.get("subscription_changes", inline.get("changes", []))
        base_dir = os.path.dirname(scenario_file)
        input_paths["scenario"] = scenario_file
    else:
        assert input_dir is not None
        input_dir = os.path.abspath(input_dir)
        discovered = discover_inputs(input_dir)
        input_paths = dict(discovered)

        def path_for(role: str, default_role: str | None = None) -> str | None:
            explicit = overrides.get(role)
            if explicit:
                return os.path.abspath(explicit)
            return discovered.get(role if role in discovered else (default_role or role))

        config_path = path_for("config")
        catalog_path = path_for("catalog")
        teams_path = path_for("teams")
        rules_path = path_for("subscriptions")
        events_path = path_for("events")
        receipts_path = path_for("receipts")
        changes_path = path_for("changes", "subscription_changes")

        if not catalog_path:
            raise KernelError(ERR_PATH, f"{input_dir} 缺少 catalog.json（事件类型清册/机位/航班）")
        if not teams_path:
            raise KernelError(ERR_PATH, f"{input_dir} 缺少 teams.json（班组与窗口容量）")
        if not rules_path:
            raise KernelError(ERR_PATH, f"{input_dir} 缺少 subscriptions.jsonl（订阅规则）")
        if not events_path:
            raise KernelError(ERR_PATH, f"{input_dir} 缺少 events.jsonl（保障事件流）")

        config_raw = load_json_object(config_path) if config_path else {}
        catalog_raw = load_json_object(catalog_path)
        teams_raw = load_json_object(teams_path)
        rule_records = load_records(rules_path, "rule_id")
        event_records = load_records(events_path, "event_id")
        receipt_records = load_records(receipts_path, "receipt_id") if receipts_path else []
        change_records = (
            load_records(changes_path, "change_id") if changes_path else []
        )
        base_dir = input_dir

    config = parse_config(config_raw)
    catalog = parse_catalog(catalog_raw, input_paths.get("catalog", scenario_file or "catalog"))
    teams = parse_teams(teams_raw, input_paths.get("teams", scenario_file or "teams"))
    rules = [parse_rule_dict(raw, str(raw.get("_source_file", "subscriptions")), int(raw.get("_source_line", 1)), teams) for raw in rule_records]
    events, rejections = _parse_events(event_records, catalog)
    receipts = _parse_receipts(receipt_records, teams)
    changes = _parse_changes(change_records, teams)

    return Scenario(
        base_dir=base_dir,
        config=config,
        catalog=catalog,
        teams=teams,
        rules=rules,
        events=events,
        rejections=rejections,
        receipts=receipts,
        changes=changes,
        input_paths=input_paths,
    )
