"""Explored-region memory hits and target prompt-score suppression."""

from __future__ import annotations

from typing import Any

from .models import Channel, HintConfig, KernelState, Level, Point, Target


def apply_exploration(
    level: Level,
    state: KernelState,
    step: Any,
    event: dict[str, Any] | None,
) -> None:
    explored = set(state.explored)
    if level.memory.auto_explore_player:
        explored.add(step.player)

    channel_ids: set[str] = set()
    if step.channel_id:
        channel_ids.add(step.channel_id)
    if event:
        for key in ("channel", "channel_id", "section_id"):
            if event.get(key) is not None:
                channel_ids.add(str(event[key]))
        if isinstance(event.get("channel_ids"), list):
            channel_ids.update(str(value) for value in event["channel_ids"])
        event_type = str(event.get("type", event.get("action", ""))).lower()
        if event_type in {"explore", "explore_channel", "enter_channel", "discover"}:
            if level.memory.explore_channels_on_enter:
                for channel_id in channel_ids:
                    channel = level.channels.get(channel_id)
                    if channel is not None:
                        explored.update(channel.cells)
        explicit_cells = event.get("explore_cells")
        if isinstance(explicit_cells, list):
            for cell in explicit_cells:
                if isinstance(cell, (list, tuple)) and len(cell) >= 2:
                    explored.add((int(cell[0]), int(cell[1])))
        if "explore_cell" in event:
            cell = event["explore_cell"]
            if isinstance(cell, (list, tuple)) and len(cell) >= 2:
                explored.add((int(cell[0]), int(cell[1])))

    # A plain channel_id on the step is an explicit entrance annotation.
    if step.channel_id and level.memory.explore_channels_on_enter:
        channel = level.channels.get(step.channel_id)
        if channel is not None:
            explored.update(channel.cells)

    state.explored = frozenset(explored)


def memory_hits(level: Level, state: KernelState) -> list[str]:
    hits: list[str] = []
    for target in level.targets:
        if _target_explored(target, state.explored):
            hits.append(target.id)
    return sorted(hits)


def target_prompt_scores(
    level: Level,
    state: KernelState,
    step_index: int,
) -> tuple[list[dict], list[str]]:
    hits = memory_hits(level, state)
    hit_set = set(hits)
    scores: list[dict] = []
    for target in level.targets:
        resolved = target.id in state.resolved
        memory_hit = target.id in hit_set
        introduced = target.id in state.introduced
        age = max(0, step_index - target.start_step)
        active = step_index >= target.start_step and not resolved
        before = target.base_score + target.urgency_per_step * age
        before = min(max(0.0, target.max_score), max(0.0, before))
        suppression = _clamp01(target.suppression)
        score = before * (1.0 - suppression) if memory_hit else before
        if not active:
            score = 0.0
        score = _round_score(score)
        scores.append(
            {
                "target_id": target.id,
                "kind": target.kind,
                "position": list(target.position),
                "importance": target.importance,
                "resolved": resolved,
                "active": active,
                "start_step": target.start_step,
                "memory_hit": memory_hit,
                "introduced": introduced,
                "suppression_gain": suppression if memory_hit else 0.0,
                "score_before_suppression": _round_score(before),
                "prompt_score": score,
                "suppressed_score": score,
                "hint_level": classify_hint_level(score, level.hints),
                "hint_level_label": hint_level_label(
                    classify_hint_level(score, level.hints), level.hints
                ),
            }
        )
    scores.sort(key=lambda item: item["target_id"])
    return scores, hits


def classify_hint_level(score: float, config: HintConfig) -> str:
    if score >= config.thresholds.get("converge", float("inf")):
        return "converge"
    if score >= config.thresholds.get("focus", float("inf")):
        return "focus"
    if score >= config.thresholds.get("light", float("inf")):
        return "light"
    return "none"


def hint_level_label(level: str, config: HintConfig) -> str:
    return config.labels.get(level, "无提示") if level != "none" else "无提示"


def _target_explored(target: Target, explored: frozenset[Point]) -> bool:
    return any(cell in explored for cell in target.cells)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _round_score(value: float) -> float:
    return round(max(0.0, float(value)), 6)
