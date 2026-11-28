"""Independent replay of the decision rules for acceptance checks.

This module deliberately does not call the engine's attention, alert, prompt,
memory, or state-transition helpers.  It reads the same inputs and reconstructs
the expected diagnostic values from the written model definition.
"""

from __future__ import annotations

import math
from typing import Any

from .engine import SessionData, evaluate_visibility
from .mathutil import angular_distance_deg, round_number, rounded_mapping
from .model import (
    ACTION_WEIGHTS,
    ALERT_GAIN_PER_SECOND,
    ATTENTION_HALF_LIFE_S,
    INTEREST_SCALE,
    MEMORY_GAIN_MULTIPLIER,
    MIN_DWELL_FOR_MEMORY_S,
    PROMPT_BUDGET,
    PROMPT_COOLDOWN_S,
    PROMPT_LEVEL_LABELS_ZH,
    PROMPT_LEVEL_TEXTS,
    PROMPT_THRESHOLD,
    SEASON_LABELS_ZH,
    STATE_LABELS_ZH,
    STATE_PROMPTED,
    STATE_UNALERTED,
    STATE_WATCHING,
    SWITCH_HALF_LIFE_S,
    WATCH_THRESHOLD,
)


def _focus(
    interaction: dict[str, Any], session: SessionData, step: int
) -> dict[str, Any]:
    selected = interaction.get("select_constellation")
    if selected:
        item = session.constellation_map[selected]
        return {
            "constellation": selected,
            "method": "select",
            "star_id": None,
            "angular_distance_deg": None,
            "constellation_name_zh": item["name_zh"],
        }
    view = interaction["view"]
    best: tuple[float, float, str] | None = None
    for star in session.stars:
        if star["mag"] > session.limits["visible_magnitude_limit"]:
            continue
        distance = angular_distance_deg(
            float(view["ra_deg"]),
            float(view["dec_deg"]),
            star["ra_deg"],
            star["dec_deg"],
        )
        if distance <= float(view["fov_deg"]) / 2.0:
            candidate = (distance, star["mag"], star["id"])
            if best is None or candidate < best:
                best = candidate
    if best is None:
        return {
            "constellation": None,
            "method": "none",
            "star_id": None,
            "angular_distance_deg": None,
            "constellation_name_zh": None,
        }
    distance, _, star_id = best
    star = next(item for item in session.stars if item["id"] == star_id)
    return {
        "constellation": star["constellation"],
        "method": "nearest_star",
        "star_id": star_id,
        "angular_distance_deg": round_number(distance),
        "constellation_name_zh": session.constellation_map[star["constellation"]]["name_zh"],
    }


def _interest(credit: float, pressure: float) -> float:
    adjusted = max(0.0, credit) / (1.0 + max(0.0, pressure))
    return 100.0 * (1.0 - math.exp(-adjusted / INTEREST_SCALE))


def _level(ordinal: int, budget: int) -> str:
    remaining = budget - ordinal
    if remaining <= 0:
        return "closing"
    if remaining <= max(1, budget // 3):
        return "emphasis"
    return "light"


def replay_reference(session: SessionData) -> dict[str, Any]:
    ids = sorted(session.constellation_map)
    credit = {key: 0.0 for key in ids}
    pressure = {key: 0.0 for key in ids}
    alert = {key: 0.0 for key in ids}
    states = {key: STATE_UNALERTED for key in ids}
    memory: dict[str, dict[str, Any]] = {}
    observed: set[str] = set()
    delivered: set[str] = set()
    prompts: list[dict[str, Any]] = []
    step_transitions_all: list[dict[str, Any]] = []
    previous_time: float | None = None
    last_focus: str | None = None
    last_prompt_t: float | None = None
    switch_events = 0
    revisit_events = 0
    total_focus_duration = 0.0
    steps: list[dict[str, Any]] = []

    def add_memory(constellation_id: str, source: str, step: int) -> dict[str, Any]:
        record = memory.get(constellation_id)
        first = record is None
        if record is None:
            record = {
                "constellation": constellation_id,
                "first_step": step,
                "first_source": source,
                "sources": [source],
                "last_seen_step": step,
                "revisit_count": 0,
            }
            memory[constellation_id] = record
        elif source not in record["sources"]:
            record["sources"].append(source)
            record["last_seen_step"] = step
        return {
            "constellation": constellation_id,
            "source": source,
            "step": step,
            "first_memory": first,
        }

    for step, raw in enumerate(session.interactions):
        interaction = {
            "logical_t_s": float(raw["logical_t_s"]),
            "action": str(raw["action"]),
            "duration_s": float(raw["duration_s"]),
            "view": raw.get("view"),
            "select_constellation": raw.get("select_constellation"),
        }
        logical_t = interaction["logical_t_s"]
        delta_t = 0.0 if previous_time is None else logical_t - previous_time
        wall_time = session.wall_time(logical_t)
        _, candidate_ids = evaluate_visibility(session, wall_time, step)
        attention_factor = 0.5 ** (delta_t / ATTENTION_HALF_LIFE_S)
        switch_factor = 0.5 ** (delta_t / SWITCH_HALF_LIFE_S)
        before_total = sum(credit.values())
        before = dict(credit)
        for constellation_id in ids:
            credit[constellation_id] *= attention_factor
            pressure[constellation_id] *= switch_factor
        after_total = sum(credit.values())

        focus = _focus(interaction, session, step)
        focus_id = focus["constellation"]
        switch_event = False
        dwell_gain = 0.0
        if focus_id is not None:
            if last_focus is not None and last_focus != focus_id:
                pressure[focus_id] += 1.0
                switch_events += 1
                switch_event = True
            dwell_gain = interaction["duration_s"] * ACTION_WEIGHTS[interaction["action"]]
            credit[focus_id] += dwell_gain
            total_focus_duration += interaction["duration_s"]

        interest_values = {
            constellation_id: _interest(
                credit[constellation_id], pressure[constellation_id]
            )
            for constellation_id in ids
        }
        interests = {
            constellation_id: {
                "credit": round_number(credit[constellation_id]),
                "switch_pressure": round_number(pressure[constellation_id]),
                "interest_score": round_number(interest_values[constellation_id]),
            }
            for constellation_id in ids
        }

        actual_attention = bool(
            focus_id
            and (
                interaction["action"] == "select"
                or interaction["duration_s"] >= MIN_DWELL_FOR_MEMORY_S
            )
        )
        memory_additions: list[dict[str, Any]] = []
        if actual_attention and focus_id is not None:
            if focus_id in observed:
                record = memory.get(focus_id)
                if record is not None:
                    record["revisit_count"] += 1
                    record["last_seen_step"] = step
                    revisit_events += 1
            else:
                observed.add(focus_id)
            memory_additions.append(add_memory(focus_id, "observed", step))

        memory_hits = []
        for constellation_id in candidate_ids:
            if constellation_id in memory:
                record = memory[constellation_id]
                memory_hits.append(
                    {
                        "constellation": constellation_id,
                        "memory_sources": list(record["sources"]),
                        "first_step": record["first_step"],
                        "gain_multiplier": MEMORY_GAIN_MULTIPLIER,
                        "reason": "already_introduced",
                        "still_in_candidate_set": True,
                    }
                )

        candidate_alerts = []
        step_transitions = []
        for constellation_id in candidate_ids:
            candidate = session.constellation_map[constellation_id]
            actual_focus = actual_attention and focus_id == constellation_id
            skip_gain = constellation_id in observed or actual_focus
            gap = max(
                0.0,
                candidate["representative_strength"]
                - interest_values[constellation_id] / 100.0,
            )
            memory_hit = constellation_id in memory
            multiplier = MEMORY_GAIN_MULTIPLIER if memory_hit else 1.0
            previous_alert = alert[constellation_id]
            gain = 0.0
            if not skip_gain:
                gain = gap * delta_t * ALERT_GAIN_PER_SECOND * multiplier
                alert[constellation_id] += gain
            new_alert = alert[constellation_id]
            state_before = states[constellation_id]
            crossings: list[str] = []
            if state_before == STATE_UNALERTED and previous_alert < WATCH_THRESHOLD <= new_alert:
                states[constellation_id] = STATE_WATCHING
                crossings.append(STATE_WATCHING)
            if (
                states[constellation_id] == STATE_WATCHING
                and previous_alert < PROMPT_THRESHOLD <= new_alert
            ):
                states[constellation_id] = STATE_PROMPTED
                crossings.append(STATE_PROMPTED)
            previous_state = state_before
            for target_state in crossings:
                threshold = (
                    WATCH_THRESHOLD if target_state == STATE_WATCHING else PROMPT_THRESHOLD
                )
                transition = {
                    "step": step,
                    "logical_t_s": round_number(logical_t),
                    "constellation": constellation_id,
                    "from_state": previous_state,
                    "to_state": target_state,
                    "from_state_zh": STATE_LABELS_ZH[previous_state],
                    "to_state_zh": STATE_LABELS_ZH[target_state],
                    "previous_alert": round_number(previous_alert),
                    "alert": round_number(new_alert),
                    "crossed_threshold": threshold,
                }
                step_transitions.append(transition)
                step_transitions_all.append(transition)
                previous_state = target_state
            candidate_alerts.append(
                {
                    "constellation": constellation_id,
                    "representative_strength": candidate["representative_strength"],
                    "interest_score": round_number(interests[constellation_id]["interest_score"]),
                    "interest_gap": round_number(gap),
                    "delta_t_s": round_number(delta_t),
                    "memory_hit": memory_hit,
                    "gain_multiplier": multiplier,
                    "skip_gain": skip_gain,
                    "skip_reason": (
                        "observed"
                        if constellation_id in observed
                        else "actual_focus"
                        if actual_focus
                        else None
                    ),
                    "gain": round_number(gain),
                    "previous_alert": round_number(previous_alert),
                    "alert": round_number(new_alert),
                    "state": states[constellation_id],
                    "crossings": crossings,
                }
            )

        ready = [
            constellation_id
            for constellation_id in candidate_ids
            if states[constellation_id] == STATE_PROMPTED
            and constellation_id not in delivered
            and constellation_id not in observed
            and not (actual_attention and focus_id == constellation_id)
        ]
        ready.sort(
            key=lambda constellation_id: (
                -session.constellation_map[constellation_id]["representative_strength"],
                -alert[constellation_id],
                constellation_id,
            )
        )
        prompt: dict[str, Any] | None = None
        deferred: list[dict[str, Any]] = []
        if ready:
            if len(prompts) >= PROMPT_BUDGET:
                for constellation_id in ready:
                    deferred.append(
                        {
                            "step": step,
                            "logical_t_s": round_number(logical_t),
                            "constellation": constellation_id,
                            "name_zh": session.constellation_map[constellation_id]["name_zh"],
                            "representative_strength": session.constellation_map[constellation_id][
                                "representative_strength"
                            ],
                            "reason": "budget_exhausted",
                            "reason_zh": "提示预算不足",
                            "winner": None,
                        }
                    )
            elif last_prompt_t is not None and logical_t - last_prompt_t < PROMPT_COOLDOWN_S:
                for constellation_id in ready:
                    deferred.append(
                        {
                            "step": step,
                            "logical_t_s": round_number(logical_t),
                            "constellation": constellation_id,
                            "name_zh": session.constellation_map[constellation_id]["name_zh"],
                            "representative_strength": session.constellation_map[constellation_id][
                                "representative_strength"
                            ],
                            "reason": "cooldown",
                            "reason_zh": "提示冷却中",
                            "winner": None,
                        }
                    )
            else:
                selected = ready[0]
                for constellation_id in ready[1:]:
                    deferred.append(
                        {
                            "step": step,
                            "logical_t_s": round_number(logical_t),
                            "constellation": constellation_id,
                            "name_zh": session.constellation_map[constellation_id]["name_zh"],
                            "representative_strength": session.constellation_map[constellation_id][
                                "representative_strength"
                            ],
                            "reason": "same_step_priority",
                            "reason_zh": "同一时刻选择了更高优先级候选",
                            "winner": selected,
                        }
                    )
                ordinal = len(prompts) + 1
                prompt_level = _level(ordinal, PROMPT_BUDGET)
                candidate = session.constellation_map[selected]
                prompt = {
                    "prompt_id": f"P{ordinal:03d}",
                    "step": step,
                    "logical_t_s": round_number(logical_t),
                    "constellation": selected,
                    "name_zh": candidate["name_zh"],
                    "level": prompt_level,
                    "level_zh": PROMPT_LEVEL_LABELS_ZH[prompt_level],
                    "ordinal": ordinal,
                    "budget": PROMPT_BUDGET,
                    "alert": round_number(alert[selected]),
                    "representative_strength": candidate["representative_strength"],
                    "priority": {
                        "representative_strength": candidate["representative_strength"],
                        "alert": round_number(alert[selected]),
                    },
                    "text": PROMPT_LEVEL_TEXTS[prompt_level].format(
                        name=candidate["name_zh"],
                        season=SEASON_LABELS_ZH[session.session["season"]],
                    ),
                }
                prompts.append(prompt)
                delivered.add(selected)
                memory_additions.append(add_memory(selected, "prompt", step))
                last_prompt_t = logical_t
        for item in deferred:
            item["state"] = states[item["constellation"]]
            item["alert"] = round_number(alert[item["constellation"]])

        previous_time = logical_t
        if focus_id is not None:
            last_focus = focus_id
        state_after = {
            "previous_time_s": round_number(previous_time),
            "last_focus": last_focus,
            "last_prompt_t_s": None if last_prompt_t is None else round_number(last_prompt_t),
            "prompt_count": len(prompts),
            "switch_events": switch_events,
            "revisit_events": revisit_events,
            "total_focus_duration_s": round_number(total_focus_duration),
            "attention_credit": rounded_mapping(credit, 12),
            "switch_pressure": rounded_mapping(pressure, 12),
            "alert": rounded_mapping(alert, 12),
            "states": {key: states[key] for key in ids},
            "observed": sorted(observed),
            "memory_ids": sorted(memory),
            "delivered_prompts": sorted(delivered),
        }
        steps.append(
            {
                "step": step,
                "delta_t_s": round_number(delta_t),
                "focus": focus,
                "attention_decay": {
                    "delta_t_s": round_number(delta_t),
                    "attention_factor": round_number(attention_factor, 12),
                    "switch_factor": round_number(switch_factor, 12),
                    "credit_before_total": round_number(before_total),
                    "credit_after_decay_total": round_number(after_total),
                    "focus_credit_before": (
                        None
                        if focus_id is None
                        else round_number(before.get(focus_id, 0.0))
                    ),
                    "dwell_gain": round_number(dwell_gain),
                    "switch_event": switch_event,
                    "switch_pressure_after": (
                        None if focus_id is None else round_number(pressure[focus_id])
                    ),
                },
                "candidate_ids": candidate_ids,
                "interests": interests,
                "candidate_alerts": candidate_alerts,
                "alert_transitions": step_transitions,
                "memory_hits": memory_hits,
                "memory_additions": memory_additions,
                "prompt": prompt,
                "deferred_prompts": deferred,
                "observed_ids": sorted(observed),
                "state_after": state_after,
            }
        )
    return {
        "steps": steps,
        "prompts": prompts,
        "transitions": step_transitions_all,
        "observed": sorted(observed),
        "memory": memory,
        "candidate_ids": sorted(
            {
                constellation_id
                for step in steps
                for constellation_id in step["candidate_ids"]
            }
        ),
        "state_after": steps[-1]["state_after"],
    }


COMPARED_STEP_FIELDS = (
    "delta_t_s",
    "focus",
    "attention_decay",
    "candidate_ids",
    "interests",
    "candidate_alerts",
    "alert_transitions",
    "memory_hits",
    "memory_additions",
    "prompt",
    "deferred_prompts",
    "observed_ids",
    "state_after",
)


def verify_timeline(
    session: SessionData,
    timeline: dict[str, Any],
    truth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    reference = replay_reference(session)
    actual_steps = timeline.get("steps", [])
    comparisons = []
    first_mismatch = None
    mismatch_detail = None
    for index in range(max(len(reference["steps"]), len(actual_steps))):
        expected = reference["steps"][index] if index < len(reference["steps"]) else None
        actual = actual_steps[index] if index < len(actual_steps) else None
        different_fields: list[str] = []
        if expected is None or actual is None:
            different_fields = ["missing_step"]
        else:
            for field in COMPARED_STEP_FIELDS:
                if expected.get(field) != actual.get(field):
                    different_fields.append(field)
        matched = not different_fields
        comparisons.append({"step": index, "match": matched})
        if not matched and first_mismatch is None:
            first_mismatch = index
            mismatch_detail = {
                "step": index,
                "different_fields": different_fields,
                "expected": (
                    None
                    if expected is None
                    else {field: expected.get(field) for field in different_fields}
                ),
                "actual": (
                    None
                    if actual is None
                    else {field: actual.get(field) for field in different_fields}
                ),
            }

    truth_checks: list[dict[str, Any]] = []
    if truth is not None:
        expected_truth = truth.get("sample_expectations", {})
        actual_candidates = reference["candidate_ids"]
        actual_observed = reference["observed"]
        actual_prompts = reference["prompts"]
        actual_prompted = [prompt["constellation"] for prompt in actual_prompts]
        actual_levels = [prompt["level"] for prompt in actual_prompts]
        actual_unguided = sorted(set(actual_candidates) - set(actual_prompted))
        actual_missed = sorted(
            set(actual_candidates) - set(actual_observed) - set(actual_prompted)
        )
        checks = {
            "observable_candidate_ids": (
                expected_truth.get("observable_candidate_ids"),
                actual_candidates,
            ),
            "observed_ids": (expected_truth.get("observed_ids"), actual_observed),
            "prompt_count": (expected_truth.get("prompt_count"), len(actual_prompts)),
            "prompt_levels": (expected_truth.get("prompt_levels"), actual_levels),
            "unguided_ids": (expected_truth.get("unguided_ids"), actual_unguided),
            "missed_ids": (expected_truth.get("missed_ids"), actual_missed),
        }
        for name, (expected_value, actual_value) in checks.items():
            truth_checks.append(
                {
                    "check": name,
                    "match": expected_value == actual_value,
                    "expected": expected_value,
                    "actual": actual_value,
                }
            )
    truth_match = all(item["match"] for item in truth_checks)
    return {
        "schema_version": 1,
        "match": first_mismatch is None and len(reference["steps"]) == len(actual_steps),
        "first_mismatch_step": first_mismatch,
        "reference_step_count": len(reference["steps"]),
        "actual_step_count": len(actual_steps),
        "step_comparisons": comparisons,
        "mismatch_detail": mismatch_detail,
        "truth_match": truth_match,
        "truth_checks": truth_checks,
        "overall_match": first_mismatch is None
        and len(reference["steps"]) == len(actual_steps)
        and truth_match,
    }
