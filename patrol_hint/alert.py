"""Bounded alert accumulation/decay and threshold-state classification."""

from __future__ import annotations

from typing import Iterable

import numpy as np

from .models import AlertConfig, KernelState, Point


def apply_alert_step(
    state: KernelState,
    step: int,
    player: Point,
    visible: bool,
    same_cell: bool,
    config: AlertConfig,
) -> dict:
    """Apply one alert step to ``state`` and return serializable diagnostics."""

    stationary = state.previous_player is not None and state.previous_player == player
    disengaged = False
    decay = 0.0

    if visible:
        gain = config.gain_per_visible_step
        if same_cell:
            gain *= config.same_cell_gain_multiplier
        next_alert = min(config.maximum, state.alert + gain)
        state.visible_streak += 1
        state.unseen_streak = 0
    else:
        state.visible_streak = 0
        state.unseen_streak += 1
        decay = (
            config.stationary_decay_per_step
            if stationary
            else config.unseen_decay_per_step
        )
        if state.unseen_streak >= config.disengaged_after_steps:
            disengaged = True
            decay += config.disengaged_decay_per_step
        next_alert = max(0.0, state.alert - decay)

    next_alert = _bounded_round(next_alert, config.maximum, config.round_digits)
    if next_alert == 0.0:
        next_alert = 0.0
    state.alert = next_alert
    state.previous_player = player
    alert_state, alert_state_label = classify_alert(next_alert, config.thresholds)

    return {
        "alert": next_alert,
        "alert_value": next_alert,
        "alert_state": alert_state,
        "alert_level": alert_state,
        "threshold_state": alert_state,
        "alert_state_label": alert_state_label,
        "visible_streak": state.visible_streak,
        "unseen_streak": state.unseen_streak,
        "stationary": stationary,
        "disengaged": disengaged,
        "decay_applied": _round(decay, config.round_digits),
        "bounded": 0.0 <= next_alert <= config.maximum,
    }


def classify_alert(alert: float, thresholds: dict[str, float]) -> tuple[str, str]:
    if alert >= thresholds.get("converge", float("inf")):
        return "converge", "收束警觉"
    if alert >= thresholds.get("focus", float("inf")):
        return "focus", "重点警觉"
    if alert >= thresholds.get("light", float("inf")):
        return "light", "轻度警觉"
    return "none", "未触发"


def audit_alert_reference(
    values: Iterable[float],
    expected: Iterable[float],
    maximum: float,
    atol: float = 1e-9,
) -> dict:
    """NumPy-based reference comparison used by generated-fixture checks."""

    actual_array = np.asarray(list(values), dtype=np.float64)
    expected_array = np.asarray(list(expected), dtype=np.float64)
    bounded = bool(
        np.all((actual_array >= 0.0) & (actual_array <= maximum))
    )
    if actual_array.shape != expected_array.shape:
        return {
            "ok": False,
            "bounded": bounded,
            "reason": "shape_mismatch",
            "actual_shape": list(actual_array.shape),
            "expected_shape": list(expected_array.shape),
        }
    mismatch = np.flatnonzero(~np.isclose(actual_array, expected_array, atol=atol, rtol=0.0))
    if mismatch.size:
        index = int(mismatch[0])
        return {
            "ok": False,
            "bounded": bounded,
            "first_mismatch_step": index,
            "actual": float(actual_array[index]),
            "expected": float(expected_array[index]),
        }
    return {"ok": bool(bounded), "bounded": bounded, "first_mismatch_step": None}


def _bounded_round(value: float, maximum: float, digits: int) -> float:
    clamped = max(0.0, min(maximum, float(value)))
    return round(clamped, digits)


def _round(value: float, digits: int) -> float:
    return round(float(value), digits)
