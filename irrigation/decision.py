"""Daily demand-level decisions from smoothed state posteriors."""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from .constants import (
    DEMAND_LABELS_ZH,
    STATE_LABELS,
    STATE_LABELS_ZH,
)


def demand_level_for_storage(
    storage_moisture: float,
    lower_threshold: float,
    upper_threshold: float,
) -> str:
    if storage_moisture < lower_threshold:
        return "HIGH"
    if storage_moisture > upper_threshold:
        return "LOW"
    return "MEDIUM"


def demand_level_for_state(state_index: int, zone: dict[str, Any]) -> str:
    soil = zone["soil"]
    configured = soil.get("state_moisture_means")
    if configured:
        names = ("deficit", "suitable", "excess")
        storage = float(configured[names[int(state_index)]])
    else:
        storage = float(
            [
                float(soil["lower_threshold"]) * 0.75,
                (float(soil["lower_threshold"]) + float(soil["upper_threshold"]))
                / 2.0,
                float(soil["upper_threshold"]) * 1.12,
            ][int(state_index)]
        )
    return demand_level_for_storage(
        storage,
        float(soil["lower_threshold"]),
        float(soil["upper_threshold"]),
    )


def _reliability(
    missing_context: dict[str, Any],
    radius: int,
    confidence: float,
) -> dict[str, Any]:
    in_run = bool(missing_context.get("in_missing_run"))
    since = missing_context.get("days_since_last_missing")
    until = missing_context.get("days_until_next_missing")
    near = (
        in_run
        or (since is not None and int(since) <= radius)
        or (until is not None and int(until) <= radius)
    )
    penalty = 0.0
    if in_run:
        penalty = 0.30
    elif near:
        penalty = 0.12
    return {
        "near_missing": bool(near),
        "in_missing_run": in_run,
        "reliability": float(max(0.0, 1.0 - penalty)),
        "reason": (
            "当日处于连续缺测段，土壤湿度为插补值，证据可信度下降"
            if in_run
            else (
                "临近缺测段，插补平滑可能削弱真实波动，证据可信度下降"
                if near
                else "观测完整，可信度未因缺测下调"
            )
        ),
    }


def decide_zone(
    zone: dict[str, Any],
    posterior: Iterable[Iterable[float]],
    dates: list[str],
    decisions_config: dict[str, Any],
    daily_missing_context: list[dict[str, Any]],
    final_parameters: dict[str, Any],
) -> dict[str, Any]:
    posterior = np.asarray(posterior, dtype=float)
    means_physical = np.asarray(
        final_parameters["emission_means_physical"], dtype=float
    )
    saturation = float(zone["soil"]["saturation"])
    lower = float(zone["soil"]["lower_threshold"])
    upper = float(zone["soil"]["upper_threshold"])
    confidence_floor = float(decisions_config.get("confidence_floor", 0.58))
    radius = int(decisions_config.get("missing_context_radius_days", 3))

    days: list[dict[str, Any]] = []
    for t in range(posterior.shape[0]):
        row = posterior[t]
        confidence = float(row.max())
        posterior_state = int(row.argmax())
        expected_normalized = float(np.dot(row, means_physical / saturation))
        expected_physical = float(np.dot(row, means_physical))
        provisional_level = demand_level_for_storage(
            expected_physical, lower, upper
        )
        review_required = confidence < confidence_floor
        level = "REVIEW" if review_required else provisional_level
        reliability = _reliability(
            daily_missing_context[t], radius, confidence
        )
        days.append(
            {
                "date": dates[t],
                "level": level,
                "level_zh": DEMAND_LABELS_ZH[level],
                "definite": not review_required,
                "provisional_level": provisional_level,
                "provisional_level_zh": DEMAND_LABELS_ZH[
                    provisional_level
                ],
                "confidence": confidence,
                "review_required": review_required,
                "review_reason": (
                    "最高后验概率低于置信度下限，禁止直接给出确定需求等级"
                    if review_required
                    else ""
                ),
                "posterior_state_index": posterior_state,
                "posterior_state_label": STATE_LABELS[posterior_state],
                "posterior_state_label_zh": STATE_LABELS_ZH[
                    STATE_LABELS[posterior_state]
                ],
                "expected_moisture_normalized": expected_normalized,
                "expected_moisture_physical": expected_physical,
                "evidence_reliability": reliability,
                "posterior_basis": {
                    "deficit": float(row[0]),
                    "suitable": float(row[1]),
                    "excess": float(row[2]),
                    "max_posterior": confidence,
                    "state_probabilities": [float(value) for value in row],
                },
                "threshold_basis": {
                    "lower_threshold": lower,
                    "upper_threshold": upper,
                    "expected_moisture_below_lower": expected_physical < lower,
                    "expected_moisture_above_upper": expected_physical > upper,
                },
            }
        )
    return {
        "zone_id": zone["zone_id"],
        "confidence_floor": confidence_floor,
        "level_definition": {
            "HIGH": "期望根区含水低于分区下限阈值，优先灌溉",
            "MEDIUM": "期望根区含水处于适宜区间，按制度安排",
            "LOW": "期望根区含水高于分区上限阈值，暂缓灌溉",
            "REVIEW": "后验置信度不足，转人工复核",
        },
        "daily": days,
    }
