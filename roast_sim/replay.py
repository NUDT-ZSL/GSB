"""Revision application and local replay comparison."""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
from typing import Any

from .config import (
    BusinessError,
    ConfigValidationError,
    Recipe,
    RoastConfig,
)
from .engine import SimulationOutcome, simulate, simulate_from_snapshot


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _revision_error(
    code: str,
    message: str,
    field_path: str,
    context: dict[str, Any] | None = None,
) -> BusinessError:
    return BusinessError(
        code=code,
        message=message,
        field_path=field_path,
        context=context or {},
    )


def validate_revision(
    config: RoastConfig,
    revision: Any,
) -> dict[str, Any]:
    errors: list[BusinessError] = []
    if not isinstance(revision, dict):
        raise ConfigValidationError(
            [
                _revision_error(
                    "ROAST_REVISION_INVALID",
                    "修订必须是对象",
                    "$",
                )
            ]
        )

    known_cards = config.card_by_id
    recipe_rounds_raw = revision.get("recipe_rounds", [])
    card_priorities_raw = revision.get("card_priorities", [])
    if not isinstance(recipe_rounds_raw, list):
        errors.append(
            _revision_error(
                "ROAST_REVISION_INVALID",
                "recipe_rounds 必须为数组",
                "recipe_rounds",
            )
        )
        recipe_rounds_raw = []
    if not isinstance(card_priorities_raw, list):
        errors.append(
            _revision_error(
                "ROAST_REVISION_INVALID",
                "card_priorities 必须为数组",
                "card_priorities",
            )
        )
        card_priorities_raw = []

    recipe_changes: list[dict[str, Any]] = []
    for index, item in enumerate(recipe_rounds_raw):
        path = f"recipe_rounds[{index}]"
        if not isinstance(item, dict):
            errors.append(
                _revision_error(
                    "ROAST_REVISION_ROUND_INVALID",
                    "配方修订项必须为对象",
                    path,
                )
            )
            continue
        round_no = item.get("round")
        if not _is_integer(round_no) or not (1 <= round_no <= config.recipe.max_rounds):
            errors.append(
                _revision_error(
                    "ROAST_REVISION_ROUND_INVALID",
                    "修订轮次必须为配置范围内的正整数",
                    f"{path}.round",
                    {"max_rounds": config.recipe.max_rounds},
                )
            )
            continue
        triggers = item.get("triggers")
        if not isinstance(triggers, list) or any(
            not isinstance(trigger, str) or not trigger for trigger in triggers
        ):
            errors.append(
                _revision_error(
                    "ROAST_REVISION_TRIGGERS_INVALID",
                    "修订 triggers 必须为非空字符串数组",
                    f"{path}.triggers",
                )
            )
            continue
        recipe_changes.append(
            {
                "round": round_no,
                "triggers": tuple(triggers),
                "previous_triggers": list(
                    config.recipe.rounds.get(round_no, ())
                ),
            }
        )

    priority_changes: list[dict[str, Any]] = []
    for index, item in enumerate(card_priorities_raw):
        path = f"card_priorities[{index}]"
        if not isinstance(item, dict):
            errors.append(
                _revision_error(
                    "ROAST_REVISION_PRIORITY_INVALID",
                    "优先级修订项必须为对象",
                    path,
                )
            )
            continue
        card_id = item.get("card_id")
        if not isinstance(card_id, str) or not card_id:
            errors.append(
                _revision_error(
                    "ROAST_REVISION_PRIORITY_INVALID",
                    "优先级修订缺少 card_id",
                    f"{path}.card_id",
                )
            )
            continue
        if card_id not in known_cards:
            errors.append(
                BusinessError(
                    code="ROAST_CARD_REFERENCE_NOT_FOUND",
                    message="优先级修订引用了不存在的卡牌",
                    field_path=f"{path}.card_id",
                    card_id=card_id,
                    context={"referenced_card_id": card_id},
                )
            )
            continue
        priority = item.get("priority")
        if not _is_integer(priority):
            errors.append(
                BusinessError(
                    code="ROAST_CARD_PRIORITY_NOT_INTEGER",
                    message="修订优先级必须为整数",
                    field_path=f"{path}.priority",
                    card_id=card_id,
                )
            )
            continue
        priority_changes.append(
            {
                "card_id": card_id,
                "priority": priority,
                "previous_priority": known_cards[card_id].priority,
            }
        )

    affected_round = revision.get("affected_round")
    if affected_round is not None and (
        not _is_integer(affected_round) or not (1 <= affected_round <= config.recipe.max_rounds)
    ):
        errors.append(
            _revision_error(
                "ROAST_REVISION_AFFECTED_ROUND_INVALID",
                "affected_round 必须为配置范围内的正整数",
                "affected_round",
                {"max_rounds": config.recipe.max_rounds},
            )
        )

    if errors:
        raise ConfigValidationError(errors)
    return {
        "description": revision.get("description"),
        "recipe_rounds": recipe_changes,
        "card_priorities": priority_changes,
        "explicit_affected_round": affected_round,
    }


def apply_revision(
    config: RoastConfig,
    revision: Any,
) -> tuple[RoastConfig, dict[str, Any]]:
    changes = validate_revision(config, revision)
    rounds = dict(config.recipe.rounds)
    for change in changes["recipe_rounds"]:
        rounds[change["round"]] = change["triggers"]
    recipe = Recipe(max_rounds=config.recipe.max_rounds, rounds=rounds)

    card_priorities = {
        change["card_id"]: change["priority"]
        for change in changes["card_priorities"]
    }
    cards = tuple(
        replace(card, priority=card_priorities.get(card.id, card.priority))
        if card.id in card_priorities
        else card
        for card in config.cards
    )
    revised = replace(
        config,
        cards=cards,
        recipe=recipe,
    )
    return revised, changes


def infer_affected_round(
    config: RoastConfig,
    changes: dict[str, Any],
    baseline: SimulationOutcome,
) -> int:
    explicit = changes["explicit_affected_round"]
    if explicit is not None:
        return explicit

    candidates: list[int] = []
    if changes["recipe_rounds"]:
        candidates.append(
            min(change["round"] for change in changes["recipe_rounds"])
        )

    for priority_change in changes["card_priorities"]:
        card_id = priority_change["card_id"]
        observed_rounds = [
            round_record["round"]
            for round_record in baseline.rounds
            if (
                card_id in round_record["effective_card_sequence"]
                or any(
                    deferred["card_id"] == card_id
                    for deferred in round_record["deferred_cards"]
                )
                or any(
                    item["card_id"] == card_id
                    for item in round_record["not_eligible_cards"]
                )
            )
        ]
        if observed_rounds:
            candidates.append(min(observed_rounds))
            continue
        card = config.card_by_id[card_id]
        if card.activation == "active":
            matching_rounds = [
                round_no
                for round_no, triggers in config.recipe.rounds.items()
                if set(triggers) & set(card.triggers)
            ]
            candidates.append(min(matching_rounds, default=1))
        else:
            candidates.append(1)

    return min(candidates) if candidates else 1


def _round_differences(
    local_round: dict[str, Any] | None,
    full_round: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if local_round is None or full_round is None:
        return [
            {
                "field": "round_presence",
                "local": local_round is not None,
                "full": full_round is not None,
            }
        ]
    differences = []
    field_map = {
        "effective_card_sequence": "生效卡牌序列",
        "state_before": "状态前值",
        "state_after": "状态后值",
        "deferred_cards": "顺延卡牌",
    }
    for field, label in field_map.items():
        local_value = local_round.get(field)
        full_value = full_round.get(field)
        if local_value != full_value:
            differences.append(
                {
                    "field": field,
                    "label": label,
                    "local": copy.deepcopy(local_value),
                    "full": copy.deepcopy(full_value),
                }
            )
    return differences


def _stage_conclusion(stage_assessment: dict[str, Any]) -> dict[str, Any]:
    return {
        "final_stage": stage_assessment["final_stage"],
        "highest_achieved_stage": stage_assessment["highest_achieved_stage"],
        "stages": [
            {
                "stage_id": stage["stage_id"],
                "achieved": stage["achieved"],
                "first_achieved_round": stage["first_achieved_round"],
                "first_achieved_after_card_id": stage[
                    "first_achieved_after_card_id"
                ],
                "satisfied_at_final": stage["satisfied_at_final"],
                "conclusion": stage["conclusion"],
                "unmet_conditions": stage["unmet_conditions"],
            }
            for stage in stage_assessment["stages"]
        ],
    }


@dataclass
class ReplayResult:
    affected_round: int
    changes: dict[str, Any]
    local_outcome: SimulationOutcome
    full_outcome: SimulationOutcome
    differences: list[dict[str, Any]]
    stage_conclusion_match: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "affected_round": self.affected_round,
            "revision": copy.deepcopy(self.changes),
            "local_replay": {
                "compared_rounds": len(self.full_outcome.rounds),
                "diff_count": len(self.differences),
                "identical": not self.differences,
                "stage_conclusion_match": self.stage_conclusion_match,
                "differences": copy.deepcopy(self.differences),
            },
        }


def local_replay(
    config: RoastConfig,
    revision: Any,
    *,
    from_round: int | None = None,
    baseline: SimulationOutcome | None = None,
    revised_full: SimulationOutcome | None = None,
) -> ReplayResult:
    revised_config, changes = apply_revision(config, revision)
    if from_round is not None:
        if not _is_integer(from_round) or not (
            1 <= from_round <= config.recipe.max_rounds
        ):
            raise ConfigValidationError(
                [
                    _revision_error(
                        "ROAST_REPLAY_FROM_ROUND_INVALID",
                        "局部重推起点必须为配置范围内的正整数",
                        "from_round",
                        {"max_rounds": config.recipe.max_rounds},
                    )
                ]
            )
        changes["explicit_affected_round"] = from_round

    baseline_outcome = baseline or simulate(config)
    affected_round = infer_affected_round(config, changes, baseline_outcome)
    snapshot = baseline_outcome.snapshot_before(affected_round)
    local_outcome = simulate_from_snapshot(revised_config, snapshot)
    full_outcome = revised_full or simulate(revised_config)

    differences: list[dict[str, Any]] = []
    for round_no in range(1, config.recipe.max_rounds + 1):
        local_round = next(
            (
                round_record
                for round_record in local_outcome.rounds
                if round_record["round"] == round_no
            ),
            None,
        )
        full_round = next(
            (
                round_record
                for round_record in full_outcome.rounds
                if round_record["round"] == round_no
            ),
            None,
        )
        round_diff = _round_differences(local_round, full_round)
        if round_diff:
            differences.append(
                {
                    "kind": "round",
                    "round": round_no,
                    "differences": round_diff,
                }
            )

    local_stage = _stage_conclusion(local_outcome.stages)
    full_stage = _stage_conclusion(full_outcome.stages)
    stage_match = local_stage == full_stage
    if not stage_match:
        differences.append(
            {
                "kind": "stage_conclusion",
                "differences": [
                    {
                        "field": "stage_conclusion",
                        "local": local_stage,
                        "full": full_stage,
                    }
                ],
            }
        )

    return ReplayResult(
        affected_round=affected_round,
        changes=changes,
        local_outcome=local_outcome,
        full_outcome=full_outcome,
        differences=differences,
        stage_conclusion_match=stage_match,
    )
