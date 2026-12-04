"""Schema validation and project loading."""

from __future__ import annotations

import json
import math
from numbers import Real
from pathlib import Path
from typing import Any

from .errors import SchemaError

RENEWAL_RULES = {"refresh", "independent", "extend"}
RENEWAL_ALIASES = {
    "refresh": "refresh",
    "刷新": "refresh",
    "independent": "independent",
    "独立": "independent",
    "叠层": "independent",
    "extend": "extend",
    "延长": "extend",
}
RENEWAL_LABELS = {
    "refresh": "刷新",
    "independent": "独立",
    "extend": "延长",
}


def normalize_renewal_rule(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return RENEWAL_ALIASES.get(value.strip().lower()) or RENEWAL_ALIASES.get(value.strip())


def is_positive_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_number(value: Any) -> bool:
    return (
        isinstance(value, Real)
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _issue(issues: list[dict], path: str, message: str) -> None:
    issues.append({"path": path, "message": message})


def validate_project(project: Any, *, raise_on_error: bool = True) -> list[dict]:
    """Validate a project and return the list of issues.

    Field paths use JSON-style indexes, for example
    ``effects[2].attribute`` or ``events[5].set.duration``.
    """

    issues: list[dict] = []
    if not isinstance(project, dict):
        _issue(issues, "$", "工程包根节点必须是对象")
        if raise_on_error:
            raise SchemaError(issues)
        return issues

    units = project.get("units")
    unit_attributes: dict[str, set[str]] = {}
    unit_ids: set[str] = set()
    if not isinstance(units, list) or not units:
        _issue(issues, "units", "必须是非空数组")
        units = []
    else:
        for index, unit in enumerate(units):
            base_path = f"units[{index}]"
            if not isinstance(unit, dict):
                _issue(issues, base_path, "必须是对象")
                continue
            unit_id = unit.get("unit_id")
            if not isinstance(unit_id, str) or not unit_id.strip():
                _issue(issues, f"{base_path}.unit_id", "必须是非空字符串")
                continue
            if unit_id in unit_ids:
                _issue(issues, f"{base_path}.unit_id", f"单位标识重复: {unit_id}")
                continue
            unit_ids.add(unit_id)
            attributes = unit.get("base_attributes")
            if not isinstance(attributes, dict) or not attributes:
                _issue(issues, f"{base_path}.base_attributes", "必须是非空对象")
                continue
            attribute_names: set[str] = set()
            for attribute, value in attributes.items():
                if not isinstance(attribute, str) or not attribute.strip():
                    _issue(
                        issues,
                        f"{base_path}.base_attributes",
                        "属性名必须是非空字符串",
                    )
                    continue
                attribute_names.add(attribute)
                if not is_number(value):
                    _issue(
                        issues,
                        f"{base_path}.base_attributes.{attribute}",
                        "基础属性值必须是有限数值",
                    )
            unit_attributes[unit_id] = attribute_names

    turns = project.get("turns")
    turn_values: set[int] = set()
    if not isinstance(turns, list) or not turns:
        _issue(issues, "turns", "必须是非空整数数组")
        turns = []
    else:
        for index, turn in enumerate(turns):
            if not isinstance(turn, int) or isinstance(turn, bool):
                _issue(issues, f"turns[{index}]", "回合编号必须是整数")
            elif turn in turn_values:
                _issue(issues, f"turns[{index}]", f"回合编号重复: {turn}")
            else:
                turn_values.add(turn)

    effects = project.get("effects")
    effect_ids: set[str] = set()
    effect_targets: dict[str, str] = {}
    if not isinstance(effects, list) or not effects:
        _issue(issues, "effects", "必须是非空数组")
        effects = []
    else:
        for index, effect in enumerate(effects):
            base_path = f"effects[{index}]"
            if not isinstance(effect, dict):
                _issue(issues, base_path, "必须是对象")
                continue
            effect_id = effect.get("effect_id")
            if not isinstance(effect_id, str) or not effect_id.strip():
                _issue(issues, f"{base_path}.effect_id", "必须是非空字符串")
                effect_id = None
            elif effect_id in effect_ids:
                _issue(
                    issues, f"{base_path}.effect_id", f"效果标识重复: {effect_id}"
                )
            else:
                effect_ids.add(effect_id)

            effect_type = effect.get("effect_type")
            if not isinstance(effect_type, str) or not effect_type.strip():
                _issue(issues, f"{base_path}.effect_type", "必须是非空字符串")

            target_unit = effect.get("target_unit")
            if not isinstance(target_unit, str) or not target_unit.strip():
                _issue(issues, f"{base_path}.target_unit", "必须是非空字符串")
            elif target_unit not in unit_ids:
                _issue(
                    issues,
                    f"{base_path}.target_unit",
                    f"引用了不存在的单位: {target_unit}",
                )
            elif effect_id:
                effect_targets[effect_id] = target_unit

            attribute = effect.get("attribute")
            if not isinstance(attribute, str) or not attribute.strip():
                _issue(issues, f"{base_path}.attribute", "必须是非空字符串")
            elif target_unit in unit_attributes and attribute not in unit_attributes[target_unit]:
                _issue(
                    issues,
                    f"{base_path}.attribute",
                    f"引用了目标单位不存在的属性: {attribute}",
                )

            increment = effect.get("increment")
            if not is_number(increment):
                _issue(issues, f"{base_path}.increment", "基础增量必须是有限数值")

            stack_limit = effect.get("stack_limit")
            if not is_positive_integer(stack_limit):
                _issue(
                    issues,
                    f"{base_path}.stack_limit",
                    "每来源叠加上限必须是正整数",
                )

            duration = effect.get("duration")
            if not is_positive_integer(duration):
                _issue(
                    issues, f"{base_path}.duration", "持续段数必须是大于零的整数"
                )

            renewal_rule = effect.get("renewal_rule")
            if normalize_renewal_rule(renewal_rule) is None:
                _issue(
                    issues,
                    f"{base_path}.renewal_rule",
                    "续期规则必须是 refresh、independent、extend（或中文刷新/独立/延长）",
                )

            source_id = effect.get("source_id")
            if not isinstance(source_id, str) or not source_id.strip():
                _issue(issues, f"{base_path}.source_id", "必须是非空字符串")

    events = project.get("events", [])
    event_ids: set[str] = set()
    if not isinstance(events, list):
        _issue(issues, "events", "必须为数组")
        events = []
    for index, event in enumerate(events):
        base_path = f"events[{index}]"
        if not isinstance(event, dict):
            _issue(issues, base_path, "必须是对象")
            continue
        event_id = event.get("event_id")
        if event_id is not None:
            if not isinstance(event_id, str) or not event_id.strip():
                _issue(issues, f"{base_path}.event_id", "必须是非空字符串")
            elif event_id in event_ids:
                _issue(
                    issues, f"{base_path}.event_id", f"事件标识重复: {event_id}"
                )
            else:
                event_ids.add(event_id)

        kind = event.get("kind", "cast")
        if kind not in {"cast", "modify_effect"}:
            _issue(
                issues,
                f"{base_path}.kind",
                "事件类型必须是 cast 或 modify_effect",
            )

        turn = event.get("turn")
        if not isinstance(turn, int) or isinstance(turn, bool):
            _issue(issues, f"{base_path}.turn", "逻辑回合必须是整数")
        elif turn not in turn_values:
            _issue(
                issues, f"{base_path}.turn", f"逻辑回合不在回合序列中: {turn}"
            )

        arrival_order = event.get("arrival_order")
        if "arrival_order" in event and (
            not isinstance(arrival_order, int) or isinstance(arrival_order, bool)
        ):
            _issue(
                issues, f"{base_path}.arrival_order", "到达顺序必须是整数"
            )

        effect_id = event.get("effect_id")
        if not isinstance(effect_id, str) or effect_id not in effect_ids:
            _issue(
                issues,
                f"{base_path}.effect_id",
                f"引用了不存在的效果: {effect_id}",
            )

        if kind == "cast":
            unit_id = event.get("unit_id")
            if unit_id is not None:
                if not isinstance(unit_id, str) or unit_id not in unit_ids:
                    _issue(
                        issues,
                        f"{base_path}.unit_id",
                        f"引用了不存在的单位: {unit_id}",
                    )
                elif effect_id in effect_targets and unit_id != effect_targets[effect_id]:
                    _issue(
                        issues,
                        f"{base_path}.unit_id",
                        "施放事件单位与效果目标单位不一致",
                    )
        elif kind == "modify_effect":
            changes = event.get("set")
            if not isinstance(changes, dict) or not changes:
                _issue(issues, f"{base_path}.set", "必须是非空对象")
            else:
                for field, value in changes.items():
                    field_path = f"{base_path}.set.{field}"
                    if field == "duration":
                        if not is_positive_integer(value):
                            _issue(
                                issues,
                                field_path,
                                "持续段数必须是大于零的整数",
                            )
                    elif field == "stack_limit":
                        if not is_positive_integer(value):
                            _issue(
                                issues,
                                field_path,
                                "每来源叠加上限必须是正整数",
                            )
                    else:
                        _issue(
                            issues,
                            field_path,
                            "只能修改 duration 或 stack_limit",
                        )

    if raise_on_error and issues:
        raise SchemaError(issues)
    return issues


def load_project(path: str | Path) -> dict:
    """Read and validate a JSON project package."""

    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            project = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SchemaError(
            [{"path": "$", "message": f"JSON 解析失败: line {exc.lineno}, column {exc.colno}"}]
        ) from exc
    except OSError as exc:
        raise OSError(f"无法读取工程包 {path}: {exc}") from exc
    validate_project(project)
    return project


def canonical_effect(project: dict, effect_id: str) -> dict | None:
    for effect in project.get("effects", []):
        if effect.get("effect_id") == effect_id:
            return effect
    return None
