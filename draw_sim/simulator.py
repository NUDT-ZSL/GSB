"""Integer-only weighted drawing and pity counter simulation."""

from __future__ import annotations

import random
from typing import Any

from .errors import InputError
from .model import Event, RarePolicy


def validate_simulation_parameters(seed: int, threshold: int, draws: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise InputError("seed 必须是整数")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0:
        raise InputError("保底阈值 threshold 必须是正整数")
    if isinstance(draws, bool) or not isinstance(draws, int) or draws <= 0:
        raise InputError("抽取次数 draws 必须是正整数")


def simulate_draws(
    *,
    seed: int,
    events: list[Event],
    threshold: int,
    draws: int,
    policy: RarePolicy,
) -> dict[str, Any]:
    validate_simulation_parameters(seed, threshold, draws)

    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    trigger_records: list[dict[str, Any]] = []
    pity_counter = 0

    for round_number in range(1, draws + 1):
        counter_before = pity_counter
        forced = policy.enabled and counter_before >= threshold

        if forced:
            branch = "guaranteed"
            effective_weights = {
                event.event_id: (
                    event.weight if event.event_id in policy.rare_ids else 0
                )
                for event in events
            }
        else:
            branch = "normal"
            effective_weights = {
                event.event_id: event.weight for event in events
            }

        total_weight = sum(effective_weights.values())
        if total_weight <= 0:
            raise InputError(f"第 {round_number} 轮有效权重总和为 0，无法抽取")

        random_integer = rng.randrange(total_weight)

        cumulative_weight = 0
        selected_event: Event | None = None
        for event in events:
            cumulative_weight += effective_weights[event.event_id]
            if random_integer < cumulative_weight:
                selected_event = event
                break

        if selected_event is None:
            raise RuntimeError(
                f"第 {round_number} 轮加权区间映射失败: "
                f"random_integer={random_integer}, total={total_weight}"
            )

        selected_is_rare = selected_event.event_id in policy.rare_ids

        if forced:
            counter_after = 0
            counter_reset = True
            trigger_record = {
                "round": round_number,
                "counter_before": counter_before,
                "counter_after": counter_after,
                "selected_event_id": selected_event.event_id,
                "selected_event_name": selected_event.name,
                "weighted_random_integer": random_integer,
                "rare_weight_total": total_weight,
            }
            trigger_records.append(trigger_record)
        elif selected_is_rare:
            counter_after = 0
            counter_reset = True
        else:
            counter_after = counter_before + 1
            counter_reset = False

        record = {
            "round": round_number,
            "branch": branch,
            "forced_by_guarantee": forced,
            "pity_counter_before": counter_before,
            "pity_counter_after": counter_after,
            "pity_counter_current": counter_after,
            "threshold": threshold,
            "weighted_random_integer": random_integer,
            "effective_total_weight": total_weight,
            "effective_weights": [
                {
                    "event_id": event.event_id,
                    "base_weight": event.weight,
                    "effective_weight": effective_weights[event.event_id],
                    "in_rare_set": event.event_id in policy.rare_ids,
                }
                for event in events
            ],
            "selected_event_id": selected_event.event_id,
            "selected_event_name": selected_event.name,
            "selected_rarity": selected_event.rarity,
            "selected_base_weight": selected_event.weight,
            "selected_effective_weight": effective_weights[selected_event.event_id],
            "selected_in_rare_set": selected_is_rare,
            "counter_reset": counter_reset,
        }
        records.append(record)
        pity_counter = counter_after

    return {
        "seed": seed,
        "threshold": threshold,
        "draws": draws,
        "rng_method": "python.random.Random(seed).randrange(integer_interval)",
        "records": records,
        "trigger_records": trigger_records,
        "warnings": [dict(warning) for warning in policy.warnings],
    }
