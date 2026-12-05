"""Budgeted progressive-hint state machine with stable candidate ordering."""

from __future__ import annotations

from typing import Any

from .models import HintConfig, KernelState, Level, Target, TimelineStep
from .memory import classify_hint_level, hint_level_label


LEVEL_ORDER = ("light", "focus", "converge")

RESOLVING_EVENT_TYPES = {
    "complete",
    "completed",
    "handoff",
    "handoff_complete",
    "deliver",
    "delivered",
    "reach",
    "reach_target",
    "target_reached",
    "interact",
    "turn_in",
}


def apply_completion_events(level: Level, state: KernelState, event: dict[str, Any] | None) -> None:
    if not event:
        return
    event_type = str(event.get("type", event.get("action", ""))).lower()
    target_id = event.get("target_id", event.get("target"))
    if target_id is None:
        target_id = event.get("resolve_target")
    resolves = event_type in RESOLVING_EVENT_TYPES
    if bool(event.get("resolve", False)) or bool(event.get("completed", False)):
        resolves = True
    if resolves and target_id is not None:
        target_id = str(target_id)
        if any(target.id == target_id for target in level.targets):
            resolved = set(state.resolved)
            resolved.add(target_id)
            state.resolved = frozenset(resolved)


def adjudicate_hints(
    level: Level,
    state: KernelState,
    timeline_step: TimelineStep,
    scores: list[dict],
) -> dict:
    config = level.hints
    target_map = {target.id: target for target in level.targets}
    candidates: list[dict] = []
    delayed: list[dict] = []

    for score in scores:
        target = target_map[score["target_id"]]
        if score["resolved"]:
            continue
        current_level = classify_hint_level(float(score["prompt_score"]), config)
        if current_level == "none":
            continue
        delivered = state.delivered_levels.get(target.id, ())
        if _rank(current_level) <= _rank_of_delivered(delivered):
            delayed.append(
                _delayed_entry(
                    score,
                    target,
                    current_level,
                    "level_already_delivered",
                    state,
                    config,
                )
            )
            continue
        candidates.append(
            {
                "target_id": target.id,
                "target": target,
                "level": current_level,
                "level_label": hint_level_label(current_level, config),
                "prompt_score": float(score["prompt_score"]),
                "importance": int(target.importance),
                "position": list(target.position),
            }
        )

    candidates.sort(key=lambda item: (-item["prompt_score"], -item["importance"], item["target_id"]))
    for rank, candidate in enumerate(candidates):
        candidate["priority_rank"] = rank

    triggers: list[dict] = []
    max_per_step = config.max_per_step
    budget_before = state.budget_remaining
    selected: list[dict] = []
    for candidate in candidates:
        target = candidate["target"]
        if len(selected) >= max_per_step:
            delayed.append(
                _delayed_entry(
                    scores_by_target(scores)[target.id],
                    target,
                    candidate["level"],
                    "same_step_priority",
                    state,
                    config,
                    rank=candidate["priority_rank"],
                )
            )
            continue
        if state.budget_remaining <= 0:
            delayed.append(
                _delayed_entry(
                    scores_by_target(scores)[target.id],
                    target,
                    candidate["level"],
                    "budget_exhausted",
                    state,
                    config,
                    rank=candidate["priority_rank"],
                )
            )
            continue
        if _in_cooldown(level, state, timeline_step.step, target.id):
            delayed.append(
                _delayed_entry(
                    scores_by_target(scores)[target.id],
                    target,
                    candidate["level"],
                    "cooldown",
                    state,
                    config,
                    rank=candidate["priority_rank"],
                )
            )
            continue

        selected.append(candidate)
        delivered = state.delivered_levels.get(target.id, ())
        new_delivered = tuple(delivered) + (candidate["level"],)
        state.delivered_levels[target.id] = new_delivered
        introduced = set(state.introduced)
        introduced.add(target.id)
        state.introduced = frozenset(introduced)
        state.last_hint_step = timeline_step.step
        state.last_hint_step_by_target[target.id] = timeline_step.step
        score_entry = scores_by_target(scores)[target.id]
        trigger_budget_before = state.budget_remaining
        state.budget_remaining = max(0, state.budget_remaining - 1)
        trigger = {
            "step": timeline_step.step,
            "time": _display_time(timeline_step.time),
            "target_id": target.id,
            "position": list(target.position),
            "kind": target.kind,
            "importance": target.importance,
            "level": candidate["level"],
            "level_label": candidate["level_label"],
            "prompt_score": _round(candidate["prompt_score"]),
            "priority_rank": candidate["priority_rank"],
            "memory_hit": score_entry["memory_hit"],
            "suppression_gain": score_entry["suppression_gain"],
            "budget_before": trigger_budget_before,
            "budget_after": state.budget_remaining,
        }
        triggers.append(trigger)

    # Keep the remainder ordered by priority, then target id, independent of the
    # order in which budget/cooldown branches happened to encounter them.
    delayed.sort(
        key=lambda item: (
            -item["prompt_score"],
            -item["importance"],
            item["target_id"],
            item["priority_rank"],
            item["reason"],
        )
    )

    return {
        "hint_level": triggers[0]["level"] if triggers else "none",
        "hint_level_label": triggers[0]["level_label"] if triggers else "无提示",
        "hint_trigger": triggers[0] if triggers else None,
        "hint_triggers": triggers,
        "delayed_candidates": delayed,
        "candidate_order": [
            {
                "rank": item["priority_rank"],
                "target_id": item["target_id"],
                "prompt_score": _round(item["prompt_score"]),
                "importance": item["importance"],
                "level": item["level"],
            }
            for item in candidates
        ],
        "budget_remaining": state.budget_remaining,
        "budget_before_step": budget_before,
        "budget_exhausted": state.budget_remaining == 0,
    }


def _delayed_entry(
    score: dict,
    target: Target,
    level: str,
    reason: str,
    state: KernelState,
    config: HintConfig,
    rank: int | None = None,
) -> dict:
    return {
        "step": score.get("step"),
        "target_id": target.id,
        "position": list(target.position),
        "importance": target.importance,
        "level": level,
        "level_label": hint_level_label(level, config),
        "prompt_score": _round(score["prompt_score"]),
        "memory_hit": score["memory_hit"],
        "priority_rank": rank,
        "reason": reason,
        "reason_label": DELAY_REASON_LABELS.get(reason, reason),
            "deferred_reason": reason,
        "budget_remaining": state.budget_remaining,
    }


DELAY_REASON_LABELS = {
    "budget_exhausted": "提示预算耗尽",
    "same_step_priority": "同一时刻优先级较低",
    "cooldown": "提示冷却中",
    "level_already_delivered": "该级别已提示",
}


def scores_by_target(scores: list[dict]) -> dict[str, dict]:
    return {score["target_id"]: score for score in scores}


def _in_cooldown(level: Level, state: KernelState, step: int, target_id: str) -> bool:
    config = level.hints
    if config.cooldown_steps <= 0:
        return False
    last_global = state.last_hint_step
    last_target = state.last_hint_step_by_target.get(target_id)
    values = [value for value in (last_global, last_target) if value is not None]
    last = max(values) if values else None
    return last is not None and step - last < config.cooldown_steps


def _rank(level: str) -> int:
    try:
        return LEVEL_ORDER.index(level)
    except ValueError:
        return -1


def _rank_of_delivered(delivered: tuple[str, ...]) -> int:
    if not delivered:
        return -1
    return max(_rank(level) for level in delivered)


def _display_time(value: float) -> int | float:
    if float(value).is_integer():
        return int(value)
    return _round(value)


def _round(value: float) -> float:
    return round(float(value), 6)
