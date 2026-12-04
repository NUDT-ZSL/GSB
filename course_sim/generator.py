"""Fixed-seed course project generator."""

from __future__ import annotations

import random

from .engine import simulate_project, timeline_digest
from .validation import RENEWAL_LABELS

DEFAULT_SEED = 20260418


def _unit(
    unit_id: str,
    name: str,
    *,
    shield: int,
    mobility: int,
    overload: int,
    armor: int,
) -> dict:
    return {
        "unit_id": unit_id,
        "name": name,
        "base_attributes": {
            "护盾": shield,
            "机动": mobility,
            "过载": overload,
            "装甲": armor,
        },
    }


def _cast(
    event_id: str,
    turn: int,
    effect_id: str,
    arrival_order: int,
    *,
    unit_id: str,
    origin: str = "scenario",
) -> dict:
    return {
        "event_id": event_id,
        "kind": "cast",
        "turn": turn,
        "effect_id": effect_id,
        "unit_id": unit_id,
        "arrival_order": arrival_order,
        "origin": origin,
    }


def generate_project(seed: int = DEFAULT_SEED) -> dict:
    """Build a deterministic teaching project for the supplied seed.

    The generated scenario deliberately puts refresh, independent and extend
    rules on the same unit.  A teacher insertion at turn 2 lowers the speed
    source's duration and stack limit *after* the third stack lands; this
    creates a transparent over-limit observation and exercises incremental
    recomputation without hiding the cause.
    """

    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    rng = random.Random(seed)

    units = [
        _unit(
            "U-01",
            "教学机甲-01",
            shield=3 + rng.randint(0, 2),
            mobility=8 + rng.randint(0, 3),
            overload=0,
            armor=10 + rng.randint(0, 3),
        ),
        _unit(
            "U-02",
            "教学机甲-02",
            shield=2 + rng.randint(0, 2),
            mobility=7 + rng.randint(0, 3),
            overload=1 + rng.randint(0, 1),
            armor=9 + rng.randint(0, 3),
        ),
    ]
    turns = list(range(12))
    effects = [
        {
            "effect_id": "FX-SHIELD-REFRESH",
            "effect_type": "刷新型护盾",
            "target_unit": "U-01",
            "attribute": "护盾",
            "increment": 6 + rng.randint(0, 2),
            "stack_limit": 1,
            "duration": 3,
            "renewal_rule": "refresh",
            "renewal_rule_label": RENEWAL_LABELS["refresh"],
            "source_id": "SRC-SHIELD-COMMAND",
            "description": "同一来源再次施放时替换剩余段数，不增加层数。",
        },
        {
            "effect_id": "FX-SPEED-INDEPENDENT",
            "effect_type": "独立叠层加速",
            "target_unit": "U-01",
            "attribute": "机动",
            "increment": 2 + rng.randint(0, 2),
            "stack_limit": 3,
            "duration": 3,
            "renewal_rule": "independent",
            "renewal_rule_label": RENEWAL_LABELS["independent"],
            "source_id": "SRC-ENGINE-BOOST",
            "description": "同一来源再次施放时追加新层，最多到叠加上限。",
        },
        {
            "effect_id": "FX-OVERLOAD-EXTEND",
            "effect_type": "延长型过载",
            "target_unit": "U-01",
            "attribute": "过载",
            "increment": 5 + rng.randint(0, 2),
            "stack_limit": 1,
            "duration": 2,
            "renewal_rule": "extend",
            "renewal_rule_label": RENEWAL_LABELS["extend"],
            "source_id": "SRC-CORE-OVERLOAD",
            "description": "同一来源再次施放时把持续段数叠加到已有层剩余段数上。",
        },
    ]

    events = [
        _cast("E-CAST-001", 0, "FX-SHIELD-REFRESH", 10, unit_id="U-01"),
        _cast("E-CAST-002", 0, "FX-SPEED-INDEPENDENT", 11, unit_id="U-01"),
        _cast("E-CAST-003", 0, "FX-OVERLOAD-EXTEND", 12, unit_id="U-01"),
        _cast("E-CAST-004", 1, "FX-SPEED-INDEPENDENT", 20, unit_id="U-01"),
        _cast("E-CAST-005", 1, "FX-OVERLOAD-EXTEND", 21, unit_id="U-01"),
        _cast("E-CAST-006", 2, "FX-SHIELD-REFRESH", 30, unit_id="U-01"),
        _cast("E-CAST-007", 2, "FX-SPEED-INDEPENDENT", 31, unit_id="U-01"),
        {
            "event_id": "E-MOD-001",
            "kind": "modify_effect",
            "turn": 2,
            "effect_id": "FX-SPEED-INDEPENDENT",
            "arrival_order": 32,
            "origin": "teacher_insert",
            "set": {"duration": 2, "stack_limit": 2},
            "reason": "教师课堂调试：缩短加速持续段数并把上限从 3 降到 2。",
        },
        _cast("E-CAST-008", 3, "FX-OVERLOAD-EXTEND", 40, unit_id="U-01"),
        _cast("E-CAST-009", 4, "FX-SHIELD-REFRESH", 50, unit_id="U-01"),
        _cast("E-CAST-010", 4, "FX-SPEED-INDEPENDENT", 51, unit_id="U-01"),
        _cast(
            "E-INSERT-CAST-002",
            4,
            "FX-SPEED-INDEPENDENT",
            52,
            unit_id="U-01",
            origin="teacher_insert",
        ),
        _cast(
            "E-INSERT-CAST-001",
            6,
            "FX-SHIELD-REFRESH",
            60,
            unit_id="U-01",
            origin="teacher_insert",
        ),
        _cast("E-CAST-011", 7, "FX-SPEED-INDEPENDENT", 70, unit_id="U-01"),
        _cast("E-CAST-012", 10, "FX-OVERLOAD-EXTEND", 100, unit_id="U-01"),
    ]
    events.sort(key=lambda item: (item["turn"], item["arrival_order"]))

    project = {
        "schema_version": "course-sim-project-v1",
        "seed": seed,
        "title": "护盾/加速/过载叠加课堂推演工程",
        "description": (
            "固定种子课程工程包：同一教学机甲同时具有刷新型护盾、"
            "独立叠层加速和延长型过载，并含教师插入施放与规则修改。"
        ),
        "rules": {
            "turn_order": [
                "existing_layers_natural_advance",
                "remove_layers_reaching_zero",
                "merge_events_by_logical_turn_and_arrival_order",
                "build_snapshot_and_evidence",
            ],
            "duration_semantics": (
                "在回合 t 落层且持续 n 段时，t..t+n-1 的回合末快照可见，"
                "在下一次自然推进中归零并移除。"
            ),
            "renewal_semantics": {
                "refresh": "替换已有层剩余段数，不增加层数。",
                "independent": "追加新层，直到当前叠加上限。",
                "extend": "在已有层剩余段数上叠加持续段数，不增加层数。",
            },
        },
        "units": units,
        "turns": turns,
        "effects": effects,
        "events": events,
    }

    truth_result = simulate_project(project)
    project["embedded_truth"] = {
        "generated_from_seed": seed,
        "timeline_digest": timeline_digest(truth_result),
        "attribute_values": [
            {
                "turn": item["turn"],
                "unit_id": item["unit_id"],
                "attribute": item["attribute"],
                "base_value": item["base_value"],
                "effect_total": item["effect_total"],
                "value": item["value"],
                "layer_count": item["layer_count"],
            }
            for item in truth_result["snapshots"]
        ],
        "expiry_event_keys": [
            {
                "turn": item["turn"],
                "unit_id": item["unit_id"],
                "attribute": item["attribute"],
                "effect_id": item["effect_id"],
                "layer_id": item["layer_id"],
                "removed_contribution": item["removed_contribution"],
                "value_after_turn_events": item["value_after_turn_events"],
            }
            for item in truth_result["expiry_events"]
        ],
        "renewal_outcomes": [
            {
                "turn": item["turn"],
                "event_id": item["event_id"],
                "effect_id": item["effect_id"],
                "renewal_rule": item["renewal_rule"],
                "action": item["action"],
                "layer_count_before": item["layer_count_before"],
                "layer_count_after": item["layer_count_after"],
            }
            for item in truth_result["renewal_comparisons"]
        ],
        "overlimit_observations": truth_result["overlimit_diagnostics"],
    }
    return project
