"""Demand-level transition detection and evidence annotation."""

from __future__ import annotations

from typing import Any

import numpy as np

from .constants import (
    DEMAND_TO_STATE,
    STATE_LABELS,
)


def _contexts_in_window(
    contexts: list[dict[str, Any]], begin: int, end: int
) -> list[dict[str, Any]]:
    low = max(0, begin)
    high = min(len(contexts) - 1, end)
    return [contexts[index] for index in range(low, high + 1)]


def _anomaly_context(
    intervals: list[dict[str, Any]], begin: int, end: int
) -> dict[str, Any] | None:
    matches = []
    for interval in intervals:
        if interval["start_index"] <= end and interval["end_index"] >= begin:
            matches.append(interval)
    if not matches:
        return None
    closest = min(matches, key=lambda item: abs(item["start_index"] - end))
    return {
        "type": closest["type"],
        "start_date": closest["start_date"],
        "end_date": closest["end_date"],
        "description": closest.get("description", ""),
    }


def _classify_factors(
    preprocessed_zone: dict[str, Any],
    zone_payload: dict[str, Any],
    begin: int,
    end: int,
    new_level: str,
    anomaly_context: dict[str, Any] | None,
    rain_trigger: float,
) -> tuple[list[str], dict[str, Any]]:
    physical = preprocessed_zone["imputed_physical"]
    rain = np.asarray(physical["precipitation"], dtype=float)[begin : end + 1]
    irrigation = np.asarray(
        zone_payload["management"]["irrigation_mm"], dtype=float
    )[begin : end + 1]
    evaporation = np.asarray(physical["evaporation"], dtype=float)[
        begin : end + 1
    ]
    temperature = np.asarray(physical["temperature"], dtype=float)[
        begin : end + 1
    ]
    missing_contexts = _contexts_in_window(
        preprocessed_zone["daily_missing_context"], begin, end
    )
    near_missing = any(
        context["any_missing_or_rejected"]
        or context["in_missing_run"]
        or (
            context.get("days_since_last_missing") is not None
            and context["days_since_last_missing"] <= 2
        )
        for context in missing_contexts
    )

    factors: list[str] = []
    rain_total = float(rain.sum())
    rain_peak = float(rain.max()) if rain.size else 0.0
    irrigation_total = float(irrigation.sum())
    evaporation_mean = float(evaporation.mean()) if evaporation.size else 0.0
    temperature_mean = float(temperature.mean()) if temperature.size else 0.0
    if rain_total >= rain_trigger:
        factors.append("precipitation")
    if irrigation_total > 0.0:
        factors.append("irrigation")
    if near_missing:
        factors.append("missing_fill")
    if anomaly_context and anomaly_context["type"] == "drought":
        factors.append("drought_stress")
    if evaporation_mean >= 6.0 or temperature_mean >= 30.0:
        factors.append("evapotranspiration")
    if not factors:
        factors.append("observation_shift")

    primary = factors[0]
    if "precipitation" in factors:
        primary = "precipitation"
    elif "irrigation" in factors:
        primary = "irrigation"
    elif "missing_fill" in factors:
        primary = "missing_fill"

    evidence = {
        "rain_total_mm": rain_total,
        "rain_peak_mm": rain_peak,
        "irrigation_total_mm": irrigation_total,
        "evaporation_mean_mm": evaporation_mean,
        "temperature_mean_c": temperature_mean,
        "near_missing": bool(near_missing),
        "new_level": new_level,
    }
    return factors, {"primary_factor": primary, **evidence}


def _missing_credibility(
    contexts: list[dict[str, Any]],
    begin: int,
    end: int,
    radius: int,
) -> dict[str, Any]:
    low = max(0, begin - radius)
    high = min(len(contexts) - 1, end + radius)
    window = _contexts_in_window(contexts, low, high)
    in_run = [
        context for context in window if context["in_missing_run"]
    ]
    near = [
        context
        for context in window
        if context["any_missing_or_rejected"]
        or context["in_missing_run"]
        or (
            context.get("days_since_last_missing") is not None
            and context["days_since_last_missing"] <= radius
        )
        or (
            context.get("days_until_next_missing") is not None
            and context["days_until_next_missing"] <= radius
        )
    ]
    if not near:
        return {
            "near_missing": False,
            "reliability_penalty": 0.0,
            "reason": "跃迁附近无缺测，可信度未因插补下调",
        }
    max_run = max(
        (int(context["run_length"]) for context in in_run),
        default=0,
    )
    if in_run:
        reason = (
            f"跃迁落在连续缺测段内（最长 {max_run} 天），"
            "土壤湿度为局部线性插补值，插补会平滑降水/灌溉造成的骤变，"
            "后验概率变化量可能被低估，需人工复核。"
        )
        penalty = 0.30
    else:
        reason = (
            "跃迁邻近缺测日（可信窗口内存在插补观测），"
            "插补降低了对短期波动的分辨力，跃迁时刻可能前后偏移，"
            "后验概率变化量应保守解读。"
        )
        penalty = 0.12
    return {
        "near_missing": True,
        "missing_run_length_days": max_run,
        "reliability_penalty": penalty,
        "reason": reason,
    }


def detect_transitions(
    zone: dict[str, Any],
    zone_payload: dict[str, Any],
    preprocessed_zone: dict[str, Any],
    decisions: dict[str, Any],
    hmm_result: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    dates = config["dates"]
    posterior = np.asarray(hmm_result["state_posterior"], dtype=float)
    daily = decisions["daily"]
    decision_config = config.get("decision", {})
    rain_trigger = float(decision_config.get("rain_trigger_mm", 3.0))
    radius = int(
        decision_config.get("missing_context_radius_days", 3)
    )
    min_delta = float(
        decision_config.get("transition_min_posterior_delta", 0.0)
    )

    transitions: list[dict[str, Any]] = []
    last_definite: int | None = None
    last_level: str | None = None
    for t, decision in enumerate(daily):
        level = decision["level"]
        if level == "REVIEW":
            continue
        if last_definite is None:
            last_definite = t
            last_level = level
            continue
        if level != last_level:
            begin = last_definite
            end = t
            anomaly_context = _anomaly_context(
                zone_payload["anomaly_intervals"], begin, end
            )
            factors, evidence = _classify_factors(
                preprocessed_zone,
                zone_payload,
                begin,
                end,
                level,
                anomaly_context,
                rain_trigger,
            )
            before_posterior = posterior[begin]
            after_posterior = posterior[end]
            delta = after_posterior - before_posterior
            old_state = DEMAND_TO_STATE.get(last_level)
            new_state = DEMAND_TO_STATE.get(level)
            credibility = _missing_credibility(
                preprocessed_zone["daily_missing_context"],
                begin,
                end,
                radius,
            )
            transitions.append(
                {
                    "zone_id": zone["zone_id"],
                    "transition_index": end,
                    "transition_date": dates[end],
                    "previous_date": dates[begin],
                    "previous_level": last_level,
                    "new_level": level,
                    "before_level": last_level,
                    "after_level": level,
                    "review_gap_days": max(0, end - begin - 1),
                    "trigger_factors": factors,
                    "primary_trigger_factor": evidence["primary_factor"],
                    "trigger_evidence": evidence,
                    "anomaly_context": anomaly_context,
                    "posterior_before": [
                        float(value) for value in before_posterior
                    ],
                    "posterior_after": [
                        float(value) for value in after_posterior
                    ],
                    "posterior_change_by_state": {
                        STATE_LABELS[index]: float(delta[index])
                        for index in range(3)
                    },
                    "posterior_change_for_new_state": (
                        float(delta[new_state]) if new_state is not None else None
                    ),
                    "posterior_change_for_old_state": (
                        float(delta[old_state]) if old_state is not None else None
                    ),
                    "max_abs_posterior_change": float(
                        np.max(np.abs(delta))
                    ),
                    "confidence_before": float(before_posterior.max()),
                    "confidence_after": float(after_posterior.max()),
                    "significant": bool(
                        np.max(np.abs(delta)) >= min_delta
                    ),
                    "credibility_warning": credibility,
                }
            )
        last_definite = t
        last_level = level
    return transitions
