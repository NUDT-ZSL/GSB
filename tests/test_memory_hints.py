from __future__ import annotations

from pathlib import Path

from patrol_hint.engine import analyze
from patrol_hint.loader import load_level
from patrol_hint.memory import target_prompt_scores
from patrol_hint.models import KernelState


def test_explored_target_is_suppressed_and_unexplored_is_not(minimal_config_factory):
    config = minimal_config_factory()
    config["explored"] = [[1, 1]]
    level = load_level(config)
    state = KernelState(explored=level.explored)
    scores, hits = target_prompt_scores(level, state, 0)
    assert hits == ["case"]
    assert scores[0]["memory_hit"] is True
    assert scores[0]["suppression_gain"] == 0.5
    assert scores[0]["prompt_score"] == 25.0

    unknown_level = load_level({**config, "explored": []})
    unknown_scores, unknown_hits = target_prompt_scores(
        unknown_level,
        KernelState(explored=frozenset()),
        0,
    )
    assert unknown_hits == []
    assert unknown_scores[0]["suppression_gain"] == 0.0
    assert unknown_scores[0]["prompt_score"] == 50.0


def test_hint_priority_budget_and_delayed_reasons():
    config = {
        "seed": 1,
        "grid": {"width": 8, "height": 4, "cells": [[0] * 8 for _ in range(4)]},
        "channels": {"C1": {"cells": [[1, 2]]}},
        "player": [
            {"step": 0, "time": 0, "position": [1, 2]},
            {"step": 1, "time": 1, "position": [1, 2]},
        ],
        "patrol": {
            "positions": [[7, 2], [7, 2]],
            "directions": ["W", "W"],
        },
        "targets": [
            {
                "id": "a_low",
                "position": [2, 0],
                "importance": 1,
                "base_score": 50,
                "urgency_per_step": 0,
            },
            {
                "id": "b_high",
                "position": [6, 0],
                "importance": 3,
                "base_score": 70,
                "urgency_per_step": 0,
            },
        ],
        "explored": [],
        "hint_budget": {"total": 1, "per_step": 1, "cooldown_steps": 0},
    }
    result = analyze(config)
    step0 = result["timeline"][0]
    assert step0["hint_trigger"]["target_id"] == "b_high"
    assert step0["hint_trigger"]["priority_rank"] == 0
    assert step0["candidate_order"][0]["target_id"] == "b_high"
    assert step0["delayed_candidates"][0]["target_id"] == "a_low"
    assert step0["delayed_candidates"][0]["reason"] == "same_step_priority"
    assert result["timeline"][1]["hint_trigger"] is None
    assert result["summary"]["budget_exhausted"] is True
    step1_delayed = result["timeline"][1]["delayed_candidates"]
    assert any(
        item["target_id"] == "a_low" and item["reason"] == "budget_exhausted"
        for item in step1_delayed
    )
    assert any(
        item["target_id"] == "b_high" and item["reason"] == "level_already_delivered"
        for item in step1_delayed
    )


def test_hint_labels_cover_all_levels_in_fixture():
    result = analyze(Path("levels/seed_42"))
    levels = [trigger["level"] for trigger in result["hint_timeline"]]
    assert levels[:3] == ["light", "focus", "converge"]
    assert result["summary"]["budget_exhausted"] is True
