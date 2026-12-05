from __future__ import annotations

import copy
from typing import Any

import pytest


@pytest.fixture
def minimal_config() -> dict[str, Any]:
    return {
        "seed": 7,
        "grid": {"width": 6, "height": 5, "cells": [[0] * 6 for _ in range(5)]},
        "obstacles": [[3, 2]],
        "channels": {"C1": {"cells": [[1, 3], [2, 3]]}},
        "player": [
            {
                "step": index,
                "time": float(index),
                "position": [1, 3] if index < 2 else [2, 3],
                "event": {"type": "enter_channel", "channel_id": "C1"}
                if index == 0
                else None,
            }
            for index in range(3)
        ],
        "patrol": {
            "positions": [[4, 3], [4, 3], [4, 3]],
            "directions": ["W", "W", "W"],
        },
        "targets": [
            {
                "id": "case",
                "position": [1, 1],
                "importance": 3,
                "base_score": 50,
                "urgency_per_step": 0,
                "memory_suppression": 0.5,
            }
        ],
        "explored": [],
        "vision": {"range_cells": 10, "half_angle_degrees": 80},
        "alert": {
            "gain_per_visible_step": 10,
            "stationary_decay_per_step": 2,
            "unseen_decay_per_step": 1,
            "disengaged_after_steps": 2,
            "disengaged_decay_per_step": 3,
            "maximum": 100,
        },
        "hint_budget": {"total": 2, "per_step": 1, "cooldown_steps": 0},
    }


@pytest.fixture
def minimal_config_factory(minimal_config):
    def factory():
        return copy.deepcopy(minimal_config)

    return factory
