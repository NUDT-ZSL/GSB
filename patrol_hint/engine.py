"""Sequential patrol/player inference kernel and serializable diagnostics."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .alert import apply_alert_step
from .hints import adjudicate_hints, apply_completion_events
from .loader import load_level
from .memory import apply_exploration, target_prompt_scores
from .models import KernelState, Level, TimelineStep
from .sightline import SightlineModel


@dataclass
class AnalysisRun:
    result: dict[str, Any]
    states_before: list[KernelState]
    states_after: list[KernelState]


class PatrolHintKernel:
    """One level's reusable deterministic simulation kernel."""

    def __init__(self, level: Level) -> None:
        self.level = level
        self.sightline = SightlineModel(
            level.width,
            level.height,
            level.blockers,
            level.vision,
        )

    def initial_state(self) -> KernelState:
        return KernelState(
            explored=frozenset(self.level.explored),
            budget_remaining=self.level.hints.total_budget,
            delivered_levels={},
            last_hint_step_by_target={},
        )

    def run(
        self,
        start_step: int = 0,
        state: KernelState | None = None,
        prefix: list[dict] | None = None,
        collect_states: bool = False,
    ) -> AnalysisRun:
        if start_step < 0 or start_step > self.level.step_count:
            raise ValueError("start_step is outside the timeline")
        current = (state or self.initial_state()).clone()
        records = list(prefix or [])
        if len(records) != start_step:
            raise ValueError("prefix length must equal start_step")

        states_before: list[KernelState] = []
        states_after: list[KernelState] = []
        for timeline_step in self.level.timeline[start_step:]:
            if collect_states:
                states_before.append(current.clone())
            record = self.step(timeline_step, current)
            records.append(record)
            if collect_states:
                states_after.append(current.clone())

        result = _build_result(self.level, records, current)
        return AnalysisRun(result=result, states_before=states_before, states_after=states_after)

    def step(self, timeline_step: TimelineStep, state: KernelState) -> dict[str, Any]:
        level = self.level
        visibility = self.sightline.evaluate(
            timeline_step.patrol,
            timeline_step.player,
            timeline_step.direction,
        )
        alert = apply_alert_step(
            state,
            timeline_step.step,
            timeline_step.player,
            bool(visibility["visible"]),
            timeline_step.patrol == timeline_step.player,
            level.alert,
        )
        apply_completion_events(level, state, timeline_step.event)
        apply_exploration(level, state, timeline_step, timeline_step.event)
        scores, hits = target_prompt_scores(level, state, timeline_step.step)
        for score in scores:
            score["step"] = timeline_step.step
        hint = adjudicate_hints(level, state, timeline_step, scores)

        record: dict[str, Any] = {
            "step": timeline_step.step,
            "time": _display_number(timeline_step.time),
            "pair": {
                "player": {
                    "position": list(timeline_step.player),
                    "time": _display_number(
                        timeline_step.player_time
                        if timeline_step.player_time is not None
                        else timeline_step.time
                    ),
                },
                "patrol": {
                    "position": list(timeline_step.patrol),
                    "direction": timeline_step.direction.name,
                    "direction_vector": [
                        timeline_step.direction.dx,
                        timeline_step.direction.dy,
                    ],
                    "angle_degrees": round(timeline_step.direction.angle_degrees, 6),
                    "time": None
                    if timeline_step.patrol_time is None
                    else _display_number(timeline_step.patrol_time),
                },
            },
            "player_position": list(timeline_step.player),
            "patrol_position": list(timeline_step.patrol),
            "patrol_direction": timeline_step.direction.name,
            "event": copy.deepcopy(timeline_step.event),
            "channel_id": timeline_step.channel_id,
            "visibility": visibility,
            "visible": bool(visibility["visible"]),
            "reason": visibility["reason"],
            "blocker": visibility["blocker"],
            "obstruction": visibility["obstruction"],
            "degenerate": visibility["degenerate"],
            "alert": alert,
            "alert_value": alert["alert"],
            "memory_hits": hits,
            "memory_hit_targets": hits,
            "prompt_scores": scores,
            "suppressed_prompt_scores": {
                score["target_id"]: score["prompt_score"] for score in scores
            },
            "targets": scores,
            "hint_level": hint["hint_level"],
            "hint_level_label": hint["hint_level_label"],
            "hint_trigger": hint["hint_trigger"],
            "hint_triggers": hint["hint_triggers"],
            "delayed_candidates": hint["delayed_candidates"],
            "candidate_order": hint["candidate_order"],
            "budget_remaining": hint["budget_remaining"],
        }
        return record


def analyze(source: Level | dict[str, Any] | str | Path) -> dict[str, Any]:
    level = source if isinstance(source, Level) else load_level(source)
    return analyze_level(level)


def analyze_level(level: Level) -> dict[str, Any]:
    return PatrolHintKernel(level).run().result


def analyze_with_snapshots(level: Level) -> AnalysisRun:
    return PatrolHintKernel(level).run(collect_states=True)


def _build_result(level: Level, records: list[dict], final_state: KernelState) -> dict[str, Any]:
    visible_steps = [record["step"] for record in records if record["visible"]]
    obstructed_steps = [
        record["step"] for record in records if record["reason"] == "OBSTRUCTED"
    ]
    target_blocked_steps = [
        record["step"] for record in records if record["reason"] == "TARGET_BLOCKED"
    ]
    out_of_fov_steps = [
        record["step"] for record in records if record["reason"] == "OUT_OF_FOV"
    ]
    out_of_range_steps = [
        record["step"] for record in records if record["reason"] == "OUT_OF_RANGE"
    ]
    trigger_records = [
        trigger
        for record in records
        for trigger in record["hint_triggers"]
    ]
    peak_record = max(records, key=lambda record: record["alert_value"]) if records else None
    memory_hit_steps = [record["step"] for record in records if record["memory_hits"]]
    alert_state_counts: dict[str, int] = {}
    for record in records:
        state_name = record["alert"]["alert_state"]
        alert_state_counts[state_name] = alert_state_counts.get(state_name, 0) + 1

    return {
        "ok": True,
        "schema_version": "1.0",
        "seed": level.seed,
        "level": {
            "width": level.width,
            "height": level.height,
            "steps": level.step_count,
            "targets": [
                {
                    "id": target.id,
                    "kind": target.kind,
                    "position": list(target.position),
                    "importance": target.importance,
                }
                for target in level.targets
            ],
            "vision": {
                "range_cells": level.vision.range_cells,
                "half_angle_degrees": level.vision.half_angle_degrees,
            },
            "alert": {
                "maximum": level.alert.maximum,
                "thresholds": dict(level.alert.thresholds),
            },
            "hint_budget": {
                "total": level.hints.total_budget,
                "per_step": level.hints.max_per_step,
                "cooldown_steps": level.hints.cooldown_steps,
                "thresholds": dict(level.hints.thresholds),
            },
        },
        "timeline": records,
        "hint_timeline": trigger_records,
        "summary": {
            "steps": len(records),
            "visible_steps": visible_steps,
            "obstructed_steps": obstructed_steps,
            "target_blocked_steps": target_blocked_steps,
            "out_of_fov_steps": out_of_fov_steps,
            "out_of_range_steps": out_of_range_steps,
            "memory_hit_steps": memory_hit_steps,
            "hint_count": len(trigger_records),
            "hint_steps": [trigger["step"] for trigger in trigger_records],
            "budget_remaining": final_state.budget_remaining,
            "budget_exhausted": final_state.budget_remaining == 0,
            "max_alert": peak_record["alert_value"] if peak_record is not None else 0.0,
            "peak_alert_step": peak_record["step"] if peak_record is not None else None,
            "final_alert": records[-1]["alert_value"] if records else 0.0,
            "alert_state_counts": alert_state_counts,
        },
    }


def _display_number(value: float) -> int | float:
    numeric = float(value)
    if numeric.is_integer():
        return int(numeric)
    return round(numeric, 6)
