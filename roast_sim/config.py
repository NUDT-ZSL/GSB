"""Configuration loading, normalization, and business validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from json import JSONDecodeError
from pathlib import Path
from typing import Any, Iterable

STATE_KEYS = ("temperature", "bean_lightness")
COMPARISON_OPERATORS = (">=", "<=", ">", "<", "==", "!=")


@dataclass(frozen=True)
class BusinessError:
    code: str
    message: str
    field_path: str = "$"
    card_id: str | None = None
    stage_id: str | None = None
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "code": self.code,
            "message": self.message,
            "field_path": self.field_path,
        }
        if self.card_id is not None:
            payload["card_id"] = self.card_id
        if self.stage_id is not None:
            payload["stage_id"] = self.stage_id
        if self.context:
            payload["context"] = self.context
        return payload


class ConfigValidationError(ValueError):
    def __init__(self, errors: Iterable[BusinessError]):
        self.errors = list(errors)
        super().__init__(f"configuration rejected with {len(self.errors)} error(s)")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error_count": len(self.errors),
            "errors": [error.to_dict() for error in self.errors],
        }


@dataclass(frozen=True)
class Bound:
    minimum: int | float
    maximum: int | float

    def clip(self, value: int | float) -> tuple[int | float, bool, str | None]:
        if value < self.minimum:
            return self.minimum, True, "lower"
        if value > self.maximum:
            return self.maximum, True, "upper"
        return value, False, None


@dataclass(frozen=True)
class Condition:
    kind: str
    target: str | None = None
    operator: str | None = None
    value: int | float | None = None
    card_id: str | None = None
    mark: str | None = None
    min_count: int = 1


@dataclass(frozen=True)
class Effect:
    target: str
    operation: str
    value: int | float


@dataclass(frozen=True)
class Card:
    id: str
    name: str
    priority: int
    import_order: int
    prerequisites: tuple[Condition, ...]
    effects: tuple[Effect, ...]
    activation: str
    triggers: tuple[str, ...]
    emits: tuple[str, ...]
    stage_marks: tuple[str, ...]


@dataclass(frozen=True)
class Stage:
    id: str
    name: str
    conditions: tuple[Condition, ...]


@dataclass(frozen=True)
class Recipe:
    max_rounds: int
    rounds: dict[int, tuple[str, ...]]


@dataclass(frozen=True)
class RoastConfig:
    initial_state: dict[str, int | float]
    bounds: dict[str, Bound]
    cards: tuple[Card, ...]
    recipe: Recipe
    stages: tuple[Stage, ...]
    source_path: str | None = None

    @property
    def card_by_id(self) -> dict[str, Card]:
        return {card.id: card for card in self.cards}


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _issue(
    errors: list[BusinessError],
    code: str,
    message: str,
    field_path: str,
    *,
    card_id: str | None = None,
    stage_id: str | None = None,
    context: dict[str, Any] | None = None,
) -> None:
    errors.append(
        BusinessError(
            code=code,
            message=message,
            field_path=field_path,
            card_id=card_id,
            stage_id=stage_id,
            context=context or {},
        )
    )


def _parse_condition(
    raw: Any,
    path: str,
    errors: list[BusinessError],
    *,
    owner_card_id: str | None = None,
    stage_id: str | None = None,
) -> Condition | None:
    if not isinstance(raw, dict):
        _issue(
            errors,
            "ROAST_PREREQUISITE_INVALID",
            "前置条件必须是对象",
            path,
            card_id=owner_card_id,
            stage_id=stage_id,
        )
        return None

    kind = raw.get("type")
    if not isinstance(kind, str) or not kind:
        _issue(
            errors,
            "ROAST_PREREQUISITE_FIELD_MISSING",
            "前置条件缺少字段 type",
            f"{path}.type",
            card_id=owner_card_id,
            stage_id=stage_id,
        )
        return None

    if kind == "state":
        target = raw.get("key")
        operator = raw.get("operator")
        value = raw.get("value")
        if not isinstance(target, str) or target not in STATE_KEYS:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "状态前置条件缺少合法字段 key",
                f"{path}.key",
                card_id=owner_card_id,
                stage_id=stage_id,
                context={"allowed_values": list(STATE_KEYS)},
            )
            return None
        if not isinstance(operator, str) or operator not in COMPARISON_OPERATORS:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "状态前置条件缺少合法字段 operator",
                f"{path}.operator",
                card_id=owner_card_id,
                stage_id=stage_id,
                context={"allowed_values": list(COMPARISON_OPERATORS)},
            )
            return None
        if not _is_number(value):
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "状态前置条件缺少数值字段 value",
                f"{path}.value",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        return Condition(kind=kind, target=target, operator=operator, value=value)

    if kind == "card_applied":
        referenced_card_id = raw.get("card_id")
        if not isinstance(referenced_card_id, str) or not referenced_card_id:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "卡牌前置条件缺少字段 card_id",
                f"{path}.card_id",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        return Condition(kind=kind, card_id=referenced_card_id)

    if kind == "mark":
        mark = raw.get("mark")
        min_count = raw.get("min_count", 1)
        if not isinstance(mark, str) or not mark:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "标记前置条件缺少字段 mark",
                f"{path}.mark",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        if not _is_integer(min_count) or min_count < 1:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "标记前置条件字段 min_count 必须为正整数",
                f"{path}.min_count",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        return Condition(kind=kind, mark=mark, min_count=min_count)

    if kind == "round":
        operator = raw.get("operator")
        value = raw.get("value")
        if not isinstance(operator, str) or operator not in COMPARISON_OPERATORS:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "轮次前置条件缺少合法字段 operator",
                f"{path}.operator",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        if not _is_integer(value) or value < 0:
            _issue(
                errors,
                "ROAST_PREREQUISITE_FIELD_MISSING",
                "轮次前置条件缺少非负整数字段 value",
                f"{path}.value",
                card_id=owner_card_id,
                stage_id=stage_id,
            )
            return None
        return Condition(kind=kind, operator=operator, value=value)

    _issue(
        errors,
        "ROAST_PREREQUISITE_INVALID",
        "不支持的前置条件类型",
        f"{path}.type",
        card_id=owner_card_id,
        stage_id=stage_id,
        context={"type": kind},
    )
    return None


def _parse_string_list(
    raw: Any,
    path: str,
    errors: list[BusinessError],
    *,
    card_id: str,
    default: tuple[str, ...],
) -> tuple[str, ...]:
    if raw is None:
        return default
    if not isinstance(raw, list):
        _issue(
            errors,
            "ROAST_CARD_FIELD_INVALID",
            "字段必须为字符串数组",
            path,
            card_id=card_id,
        )
        return default
    values: list[str] = []
    for index, item in enumerate(raw):
        if not isinstance(item, str) or not item:
            _issue(
                errors,
                "ROAST_CARD_FIELD_INVALID",
                "数组元素必须为非空字符串",
                f"{path}[{index}]",
                card_id=card_id,
            )
            continue
        values.append(item)
    return tuple(values)


def _parse_effects(
    raw: Any,
    path: str,
    errors: list[BusinessError],
    *,
    card_id: str,
) -> tuple[Effect, ...]:
    if not isinstance(raw, list):
        _issue(
            errors,
            "ROAST_EFFECT_INVALID",
            "effects 必须为数组",
            path,
            card_id=card_id,
        )
        return ()

    effects: list[Effect] = []
    for index, item in enumerate(raw):
        item_path = f"{path}[{index}]"
        if not isinstance(item, dict):
            _issue(
                errors,
                "ROAST_EFFECT_INVALID",
                "效果必须是对象",
                item_path,
                card_id=card_id,
            )
            continue
        target = item.get("target")
        operation = item.get("operation", "add")
        value = item.get("value")
        if not isinstance(target, str) or target not in STATE_KEYS:
            _issue(
                errors,
                "ROAST_EFFECT_TARGET_INVALID",
                "效果缺少合法字段 target",
                f"{item_path}.target",
                card_id=card_id,
                context={"allowed_values": list(STATE_KEYS)},
            )
            continue
        if not isinstance(operation, str) or operation not in ("add", "set"):
            _issue(
                errors,
                "ROAST_EFFECT_OPERATION_INVALID",
                "效果字段 operation 必须为 add 或 set",
                f"{item_path}.operation",
                card_id=card_id,
            )
            continue
        if not _is_number(value):
            _issue(
                errors,
                "ROAST_EFFECT_VALUE_INVALID",
                "效果缺少数值字段 value",
                f"{item_path}.value",
                card_id=card_id,
            )
            continue
        effects.append(Effect(target=target, operation=operation, value=value))
    return tuple(effects)


def _parse_bounds(
    raw: Any,
    errors: list[BusinessError],
) -> dict[str, Bound]:
    bounds: dict[str, Bound] = {}
    if not isinstance(raw, dict):
        _issue(
            errors,
            "ROAST_BOUNDS_INVALID",
            "bounds 必须为对象",
            "bounds",
        )
        return bounds
    for key in STATE_KEYS:
        item = raw.get(key)
        path = f"bounds.{key}"
        if not isinstance(item, dict):
            _issue(
                errors,
                "ROAST_BOUNDS_INVALID",
                "状态键缺少上下界定义",
                path,
            )
            continue
        minimum = item.get("min")
        maximum = item.get("max")
        if not _is_number(minimum):
            _issue(
                errors,
                "ROAST_BOUNDS_INVALID",
                "下界 min 必须为数值",
                f"{path}.min",
            )
            continue
        if not _is_number(maximum):
            _issue(
                errors,
                "ROAST_BOUNDS_INVALID",
                "上界 max 必须为数值",
                f"{path}.max",
            )
            continue
        if minimum > maximum:
            _issue(
                errors,
                "ROAST_BOUNDS_INVALID",
                "下界 min 不得大于上界 max",
                path,
            )
            continue
        bounds[key] = Bound(minimum=minimum, maximum=maximum)
    return bounds


def _parse_state(
    raw: Any,
    bounds: dict[str, Bound],
    errors: list[BusinessError],
) -> dict[str, int | float]:
    state: dict[str, int | float] = {}
    if not isinstance(raw, dict):
        _issue(
            errors,
            "ROAST_STATE_INVALID",
            "state 必须为对象",
            "state",
        )
        return state
    for key in STATE_KEYS:
        value = raw.get(key)
        if not _is_number(value):
            _issue(
                errors,
                "ROAST_STATE_INVALID",
                "初始状态缺少数值字段",
                f"state.{key}",
            )
            continue
        bound = bounds.get(key)
        if bound is not None and not (bound.minimum <= value <= bound.maximum):
            _issue(
                errors,
                "ROAST_STATE_OUT_OF_BOUNDS",
                "初始状态超出上下界",
                f"state.{key}",
                context={
                    "value": value,
                    "min": bound.minimum,
                    "max": bound.maximum,
                },
            )
        state[key] = value
    return state


def _parse_cards(
    raw: Any,
    errors: list[BusinessError],
) -> tuple[Card, ...]:
    if not isinstance(raw, list) or not raw:
        _issue(
            errors,
            "ROAST_CARDS_INVALID",
            "cards 必须为非空数组",
            "cards",
        )
        return ()

    cards: list[Card] = []
    seen_ids: set[str] = set()
    referenced_ids: list[tuple[str, str, str | None]] = []

    for index, item in enumerate(raw):
        path = f"cards[{index}]"
        if not isinstance(item, dict):
            _issue(
                errors,
                "ROAST_CARD_INVALID",
                "卡牌必须是对象",
                path,
            )
            continue

        card_id = item.get("id")
        if not isinstance(card_id, str) or not card_id:
            _issue(
                errors,
                "ROAST_CARD_ID_MISSING",
                "卡牌缺少非空字符串字段 id",
                f"{path}.id",
                card_id="<missing>",
            )
            continue
        if card_id in seen_ids:
            _issue(
                errors,
                "ROAST_CARD_ID_DUPLICATE",
                "卡牌编号重复",
                f"{path}.id",
                card_id=card_id,
            )
        seen_ids.add(card_id)

        priority = item.get("priority")
        if not _is_integer(priority):
            _issue(
                errors,
                "ROAST_CARD_PRIORITY_NOT_INTEGER",
                "卡牌优先级必须为整数",
                f"{path}.priority",
                card_id=card_id,
            )
            priority = 0

        prerequisites_raw = item.get("prerequisites")
        if prerequisites_raw is None:
            _issue(
                errors,
                "ROAST_PREREQUISITES_MISSING",
                "卡牌缺少前置条件字段 prerequisites",
                f"{path}.prerequisites",
                card_id=card_id,
            )
            prerequisites: tuple[Condition, ...] = ()
        elif not isinstance(prerequisites_raw, list):
            _issue(
                errors,
                "ROAST_PREREQUISITES_INVALID",
                "prerequisites 必须为数组",
                f"{path}.prerequisites",
                card_id=card_id,
            )
            prerequisites = ()
        else:
            parsed_conditions: list[Condition] = []
            for condition_index, condition_raw in enumerate(prerequisites_raw):
                condition = _parse_condition(
                    condition_raw,
                    f"{path}.prerequisites[{condition_index}]",
                    errors,
                    owner_card_id=card_id,
                )
                if condition is not None:
                    parsed_conditions.append(condition)
                    if condition.kind == "card_applied" and condition.card_id:
                        referenced_ids.append(
                            (
                                condition.card_id,
                                f"{path}.prerequisites[{condition_index}].card_id",
                                card_id,
                            )
                        )
            prerequisites = tuple(parsed_conditions)

        effects = _parse_effects(
            item.get("effects"),
            f"{path}.effects",
            errors,
            card_id=card_id,
        )
        activation = item.get("activation", "active")
        if activation not in ("active", "response"):
            _issue(
                errors,
                "ROAST_CARD_ACTIVATION_INVALID",
                "activation 必须为 active 或 response",
                f"{path}.activation",
                card_id=card_id,
            )
            activation = "active"

        triggers = _parse_string_list(
            item.get("triggers"),
            f"{path}.triggers",
            errors,
            card_id=card_id,
            default=(card_id,),
        )
        emits = _parse_string_list(
            item.get("emits"),
            f"{path}.emits",
            errors,
            card_id=card_id,
            default=(),
        )
        stage_marks = _parse_string_list(
            item.get("stage_marks"),
            f"{path}.stage_marks",
            errors,
            card_id=card_id,
            default=(),
        )
        name = item.get("name", card_id)
        if not isinstance(name, str):
            _issue(
                errors,
                "ROAST_CARD_FIELD_INVALID",
                "name 必须为字符串",
                f"{path}.name",
                card_id=card_id,
            )
            name = card_id

        cards.append(
            Card(
                id=card_id,
                name=name,
                priority=priority,
                import_order=index + 1,
                prerequisites=prerequisites,
                effects=effects,
                activation=activation,
                triggers=triggers,
                emits=emits,
                stage_marks=stage_marks,
            )
        )

    for referenced_id, path, owner_id in referenced_ids:
        if referenced_id not in seen_ids:
            _issue(
                errors,
                "ROAST_CARD_REFERENCE_NOT_FOUND",
                "前置条件引用了不存在的卡牌",
                path,
                card_id=referenced_id,
                context={"owner_card_id": owner_id, "referenced_card_id": referenced_id},
            )
    return tuple(cards)


def _parse_recipe(
    raw: Any,
    errors: list[BusinessError],
) -> Recipe:
    if not isinstance(raw, dict):
        _issue(
            errors,
            "ROAST_RECIPE_INVALID",
            "recipe 必须为对象",
            "recipe",
        )
        return Recipe(max_rounds=0, rounds={})

    rounds_raw = raw.get("rounds")
    if not isinstance(rounds_raw, list):
        _issue(
            errors,
            "ROAST_RECIPE_ROUNDS_MISSING",
            "recipe 缺少数组字段 rounds",
            "recipe.rounds",
        )
        return Recipe(max_rounds=0, rounds={})

    rounds: dict[int, tuple[str, ...]] = {}
    for index, item in enumerate(rounds_raw):
        path = f"recipe.rounds[{index}]"
        if not isinstance(item, dict):
            _issue(
                errors,
                "ROAST_RECIPE_ROUND_INVALID",
                "配方轮次必须是对象",
                path,
            )
            continue
        round_no = item.get("round")
        if not _is_integer(round_no) or round_no < 1:
            _issue(
                errors,
                "ROAST_RECIPE_ROUND_NOT_INTEGER",
                "配方轮次 round 必须为正整数",
                f"{path}.round",
            )
            continue
        if round_no in rounds:
            _issue(
                errors,
                "ROAST_RECIPE_ROUND_DUPLICATE",
                "配方轮次重复",
                f"{path}.round",
                context={"round": round_no},
            )
            continue
        triggers_raw = item.get("triggers")
        if not isinstance(triggers_raw, list):
            _issue(
                errors,
                "ROAST_RECIPE_TRIGGERS_INVALID",
                "轮次 triggers 必须为数组",
                f"{path}.triggers",
            )
            continue
        triggers: list[str] = []
        for trigger_index, trigger in enumerate(triggers_raw):
            if not isinstance(trigger, str) or not trigger:
                _issue(
                    errors,
                    "ROAST_RECIPE_TRIGGER_INVALID",
                    "触发来源必须为非空字符串",
                    f"{path}.triggers[{trigger_index}]",
                )
                continue
            triggers.append(trigger)
        rounds[round_no] = tuple(triggers)

    maximum_recipe_round = max(rounds, default=0)
    max_rounds = raw.get("max_rounds", maximum_recipe_round)
    if not _is_integer(max_rounds) or max_rounds < 1:
        _issue(
            errors,
            "ROAST_RECIPE_MAX_ROUNDS_INVALID",
            "max_rounds 必须为正整数",
            "recipe.max_rounds",
        )
        max_rounds = maximum_recipe_round
    if maximum_recipe_round > max_rounds:
        _issue(
            errors,
            "ROAST_RECIPE_MAX_ROUNDS_INVALID",
            "max_rounds 不得小于配方最大轮次",
            "recipe.max_rounds",
            context={"max_recipe_round": maximum_recipe_round},
        )
    if not rounds and max_rounds < 1:
        _issue(
            errors,
            "ROAST_RECIPE_EMPTY",
            "配方至少需要一个轮次",
            "recipe.rounds",
        )
    return Recipe(max_rounds=max_rounds, rounds=rounds)


def _parse_stages(
    raw: Any,
    errors: list[BusinessError],
    known_card_ids: set[str],
) -> tuple[Stage, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _issue(
            errors,
            "ROAST_STAGES_INVALID",
            "stages 必须为数组",
            "stages",
        )
        return ()

    stages: list[Stage] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw):
        path = f"stages[{index}]"
        if not isinstance(item, dict):
            _issue(
                errors,
                "ROAST_STAGE_INVALID",
                "阶段必须是对象",
                path,
            )
            continue
        stage_id = item.get("id")
        if not isinstance(stage_id, str) or not stage_id:
            _issue(
                errors,
                "ROAST_STAGE_ID_MISSING",
                "阶段缺少非空字符串字段 id",
                f"{path}.id",
                stage_id="<missing>",
            )
            continue
        if stage_id in seen_ids:
            _issue(
                errors,
                "ROAST_STAGE_ID_DUPLICATE",
                "阶段编号重复",
                f"{path}.id",
                stage_id=stage_id,
            )
        seen_ids.add(stage_id)
        name = item.get("name", stage_id)
        if not isinstance(name, str):
            _issue(
                errors,
                "ROAST_STAGE_FIELD_INVALID",
                "阶段 name 必须为字符串",
                f"{path}.name",
                stage_id=stage_id,
            )
            name = stage_id
        conditions_raw = item.get("conditions")
        if not isinstance(conditions_raw, list) or not conditions_raw:
            _issue(
                errors,
                "ROAST_STAGE_CONDITIONS_MISSING",
                "阶段缺少非空数组字段 conditions",
                f"{path}.conditions",
                stage_id=stage_id,
            )
            continue
        conditions: list[Condition] = []
        for condition_index, condition_raw in enumerate(conditions_raw):
            condition = _parse_condition(
                condition_raw,
                f"{path}.conditions[{condition_index}]",
                errors,
                stage_id=stage_id,
            )
            if condition is not None:
                conditions.append(condition)
                if (
                    condition.kind == "card_applied"
                    and condition.card_id
                    and condition.card_id not in known_card_ids
                ):
                    _issue(
                        errors,
                        "ROAST_CARD_REFERENCE_NOT_FOUND",
                        "阶段条件引用了不存在的卡牌",
                        f"{path}.conditions[{condition_index}].card_id",
                        card_id=condition.card_id,
                        stage_id=stage_id,
                        context={
                            "referenced_card_id": condition.card_id,
                            "stage_id": stage_id,
                        },
                    )
        stages.append(
            Stage(
                id=stage_id,
                name=name,
                conditions=tuple(conditions),
            )
        )
    return tuple(stages)


def validate_config(raw: Any, *, source_path: str | None = None) -> RoastConfig:
    errors: list[BusinessError] = []
    if not isinstance(raw, dict):
        _issue(
            errors,
            "ROAST_CONFIG_ROOT_INVALID",
            "配置根节点必须为对象",
            "$",
        )
        raise ConfigValidationError(errors)

    bounds = _parse_bounds(raw.get("bounds"), errors)
    initial_state = _parse_state(raw.get("state"), bounds, errors)
    cards = _parse_cards(raw.get("cards"), errors)
    recipe = _parse_recipe(raw.get("recipe"), errors)
    known_card_ids = {card.id for card in cards}
    stages = _parse_stages(raw.get("stages"), errors, known_card_ids)

    if errors:
        raise ConfigValidationError(errors)
    return RoastConfig(
        initial_state=initial_state,
        bounds=bounds,
        cards=cards,
        recipe=recipe,
        stages=stages,
        source_path=source_path,
    )


def load_config(path: str | Path) -> RoastConfig:
    config_path = Path(path)
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigValidationError(
            [
                BusinessError(
                    code="ROAST_CONFIG_READ_ERROR",
                    message=f"无法读取配置文件: {exc}",
                    field_path=str(config_path),
                )
            ]
        ) from exc
    try:
        raw = __import__("json").loads(text)
    except JSONDecodeError as exc:
        raise ConfigValidationError(
            [
                BusinessError(
                    code="ROAST_JSON_INVALID",
                    message=f"JSON 解析失败: {exc.msg}",
                    field_path=f"$ (line {exc.lineno}, column {exc.colno})",
                )
            ]
        ) from exc
    return validate_config(raw, source_path=str(config_path))
