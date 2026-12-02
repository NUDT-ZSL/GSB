"""Event pool loading, validation, and rare-policy resolution."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import InputError


@dataclass(frozen=True)
class Event:
    event_id: int
    weight: int
    rarity: str
    name: str | None = None


@dataclass(frozen=True)
class RarePolicy:
    rare_ids: frozenset[int]
    enabled: bool
    source: str
    warnings: tuple[dict[str, str], ...]


def load_json_object(path: str | Path, label: str) -> dict[str, Any]:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InputError(f"{label}文件不存在: {path}") from exc
    except OSError as exc:
        raise InputError(f"无法读取{label}文件 {path}: {exc}") from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"{label} JSON 格式错误（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"
        ) from exc

    if not isinstance(data, dict):
        raise InputError(f"{label}必须是 JSON 对象")
    return data


def load_event_pool(path: str | Path) -> list[Event]:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InputError(f"事件池文件不存在: {path}") from exc
    except OSError as exc:
        raise InputError(f"无法读取事件池文件 {path}: {exc}") from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"事件池 JSON 格式错误（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}"
        ) from exc

    if isinstance(data, dict):
        if "events" not in data:
            raise InputError("事件池 JSON 对象必须包含 events 数组")
        raw_events = data["events"]
        if not isinstance(raw_events, list):
            raise InputError("事件池对象中的 events 必须是数组")
    elif isinstance(data, list):
        raw_events = data
    else:
        raise InputError("事件池 JSON 必须是事件数组，或包含 events 数组的对象")

    if not raw_events:
        raise InputError("事件池不能为空")

    events: list[Event] = []
    seen_ids: set[int] = set()
    for position, raw_event in enumerate(raw_events, start=1):
        if not isinstance(raw_event, dict):
            raise InputError(f"事件池第 {position} 项必须是 JSON 对象")

        event_id = raw_event.get("id")
        if isinstance(event_id, bool) or not isinstance(event_id, int):
            raise InputError(f"事件池第 {position} 项的 id 必须是整数")
        if event_id in seen_ids:
            raise InputError(f"事件 ID 重复: {event_id}")

        weight = raw_event.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, int):
            raise InputError(f"事件 {event_id} 的 weight 必须是整数")
        if weight < 0:
            raise InputError(f"事件 {event_id} 的 weight 不能为负数: {weight}")

        rarity = raw_event.get("rarity")
        if not isinstance(rarity, str) or not rarity.strip():
            raise InputError(f"事件 {event_id} 的 rarity 必须是非空字符串")

        name = raw_event.get("name")
        if name is not None and not isinstance(name, str):
            raise InputError(f"事件 {event_id} 的 name 必须是字符串")

        seen_ids.add(event_id)
        events.append(
            Event(
                event_id=event_id,
                weight=weight,
                rarity=rarity.strip(),
                name=name,
            )
        )

    if sum(event.weight for event in events) <= 0:
        raise InputError("事件池总权重必须大于 0，且至少包含一个正权重事件")

    return events


def load_guarantee_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}

    config = load_json_object(path, "保底参数配置")
    threshold = config.get("threshold")
    if threshold is not None and (
        isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0
    ):
        raise InputError("保底配置中的 threshold 必须是正整数")

    rare_ids = config.get("rare_ids")
    if rare_ids is not None:
        if not isinstance(rare_ids, list) or any(
            isinstance(event_id, bool) or not isinstance(event_id, int)
            for event_id in rare_ids
        ):
            raise InputError("保底配置中的 rare_ids 必须是整数数组")

    rare_rarity = config.get("rare_rarity")
    if rare_rarity is not None and (
        not isinstance(rare_rarity, str) or not rare_rarity.strip()
    ):
        raise InputError("保底配置中的 rare_rarity 必须是非空字符串")

    tolerance = config.get("tolerance")
    if tolerance is not None:
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
            raise InputError("保底配置中的 tolerance 必须是数字")
        if tolerance < 0 or tolerance != tolerance:
            raise InputError("保底配置中的 tolerance 必须是非负有限数字")

    timeline_width = config.get("timeline_width")
    if timeline_width is not None and (
        isinstance(timeline_width, bool)
        or not isinstance(timeline_width, int)
        or timeline_width <= 0
    ):
        raise InputError("保底配置中的 timeline_width 必须是正整数")

    return config


def parse_id_list(raw_value: str | list[int] | None) -> list[int] | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, list):
        values = raw_value
    elif isinstance(raw_value, str):
        if raw_value.strip() == "":
            return []
        values = raw_value.split(",")
    else:
        raise InputError("稀有事件 ID 列表格式无效")

    parsed: list[int] = []
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool):
            parsed.append(value)
            continue
        text = str(value).strip()
        try:
            parsed.append(int(text, 10))
        except ValueError as exc:
            raise InputError(f"稀有事件 ID 必须是整数: {text}") from exc
    return parsed


def resolve_rare_policy(
    events: list[Event],
    rare_ids: list[int] | None = None,
    rare_rarity: str = "rare",
) -> RarePolicy:
    warnings: list[dict[str, str]] = []

    if rare_ids is not None:
        selected_ids = set(rare_ids)
        known_ids = {event.event_id for event in events}
        unknown_ids = sorted(selected_ids - known_ids)
        if unknown_ids:
            raise InputError(f"指定的稀有事件 ID 在事件池中不存在: {unknown_ids}")
        source = "explicit_rare_ids"
    else:
        selected_ids = {
            event.event_id for event in events if event.rarity == rare_rarity
        }
        source = f"rarity_label:{rare_rarity}"

    rare_weight_total = sum(
        event.weight for event in events if event.event_id in selected_ids
    )

    if not selected_ids:
        warnings.append(
            {
                "code": "rare_set_empty",
                "message": "稀有事件集合为空，保底规则不触发；计数器仍逐轮记录，但不会强制抽取稀有事件。",
            }
        )
        enabled = False
    elif rare_weight_total <= 0:
        warnings.append(
            {
                "code": "rare_pool_zero_positive_weight",
                "message": "稀有事件集合没有正权重事件，无法按基础权重执行强制抽取；保底规则停用并记录告警。",
            }
        )
        enabled = False
    else:
        enabled = True

    return RarePolicy(
        rare_ids=frozenset(selected_ids),
        enabled=enabled,
        source=source,
        warnings=tuple(warnings),
    )
