"""Adaptive loss-scaling policy with a complete adjustment audit trail."""

from __future__ import annotations

from typing import Any


class AdaptiveLossScaler:
    """Deterministic dynamic loss scaler.

    Overflow always backs off immediately. Underflow increases the scale
    immediately because the current scale is too small to preserve small
    values. A scale also grows after ``growth_interval`` consecutive safe
    observations. Every actual scale change is appended to ``events``.
    """

    def __init__(
        self,
        initial_scale: float = 128.0,
        *,
        min_scale: float = 1.0e-4,
        max_scale: float = 2.0**24,
        backoff_factor: float = 0.5,
        growth_factor: float = 2.0,
        growth_interval: int = 3,
    ) -> None:
        if initial_scale <= 0.0:
            raise ValueError("initial_scale must be positive")
        if not 0.0 < min_scale <= initial_scale <= max_scale:
            raise ValueError("require 0 < min_scale <= initial_scale <= max_scale")
        if not 0.0 < backoff_factor < 1.0:
            raise ValueError("backoff_factor must be in (0, 1)")
        if growth_factor <= 1.0:
            raise ValueError("growth_factor must be greater than 1")
        if growth_interval < 1:
            raise ValueError("growth_interval must be at least 1")

        self.initial_scale = float(initial_scale)
        self.scale = float(initial_scale)
        self.min_scale = float(min_scale)
        self.max_scale = float(max_scale)
        self.backoff_factor = float(backoff_factor)
        self.growth_factor = float(growth_factor)
        self.growth_interval = int(growth_interval)
        self.safe_streak = 0
        self.events: list[dict[str, Any]] = []

    def policy(self) -> dict[str, Any]:
        return {
            "name": "overflow_backoff_safe_growth",
            "initial_scale": self.initial_scale,
            "min_scale": self.min_scale,
            "max_scale": self.max_scale,
            "backoff_factor": self.backoff_factor,
            "growth_factor": self.growth_factor,
            "growth_interval": self.growth_interval,
            "overflow_rule": "overflow -> max(min_scale, scale * backoff_factor)",
            "underflow_rule": "underflow -> min(max_scale, scale * growth_factor)",
            "growth_rule": (
                "consecutive_safe >= growth_interval -> "
                "min(max_scale, scale * growth_factor)"
            ),
        }

    def observe(
        self,
        step: int,
        *,
        overflow: bool,
        underflow: bool,
        details: dict[str, Any] | None = None,
        phase: str = "step",
    ) -> dict[str, Any] | None:
        """Observe one solve and return an adjustment event if scale changed."""

        before = self.scale
        safe_streak_before = self.safe_streak
        trigger: str | None = None
        condition: str | None = None
        after = before

        if overflow:
            trigger = "overflow"
            condition = "overflow or non-finite scaled RHS/solution"
            after = max(self.min_scale, before * self.backoff_factor)
            self.safe_streak = 0
        elif underflow:
            trigger = "underflow"
            condition = "scaled RHS/solution rounded to zero"
            after = min(self.max_scale, before * self.growth_factor)
            self.safe_streak = 0
        else:
            self.safe_streak += 1
            if self.safe_streak >= self.growth_interval:
                trigger = "safe_streak"
                condition = (
                    f"{self.safe_streak} consecutive safe steps reached "
                    f"growth_interval={self.growth_interval}"
                )
                after = min(self.max_scale, before * self.growth_factor)
                self.safe_streak = 0

        self.scale = float(after)
        if trigger is None or after == before:
            return None

        event = {
            "sequence": len(self.events) + 1,
            "step": int(step),
            "phase": phase,
            "trigger": trigger,
            "trigger_condition": condition,
            "before_scale": float(before),
            "after_scale": float(after),
            "safe_streak_before": int(safe_streak_before),
            "safe_streak_after": int(self.safe_streak),
            "details": details or {},
        }
        self.events.append(event)
        return event

    def snapshot(self) -> dict[str, Any]:
        return {
            "policy": self.policy(),
            "initial_scale": self.initial_scale,
            "final_scale": self.scale,
            "safe_streak": self.safe_streak,
            "events": list(self.events),
        }
