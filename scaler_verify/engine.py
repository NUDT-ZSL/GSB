"""Tick-by-tick scaling decision replay engine.

Decision pipeline per (service, tick):
  1. desired replicas from the (already gap-filled) metric value via the
     normalized formula + rounding rule, clamped into [min, max];
  2. direction = up / down / none against current replicas;
  3. cooldown suppression per direction;
  4. max-step clamp of the adjustment magnitude;
  5. inventory-deduction protection: scale-down never goes below
     min_alive for protected services.

The engine is deterministic and resumable: callers may seed it with a
previously persisted service state to continue from the last complete
tick, which is what the SQLite snapshot resume and the incremental
recompute both rely on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .model import Decision, FilledMetric, ProtectionRecord, ScalingPolicy


@dataclass
class ServiceState:
    replicas: int
    last_up_tick: Optional[int] = None
    last_down_tick: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "replicas": self.replicas,
            "last_up_tick": self.last_up_tick,
            "last_down_tick": self.last_down_tick,
        }

    @staticmethod
    def from_dict(doc: Dict[str, Any]) -> "ServiceState":
        return ServiceState(
            replicas=int(doc["replicas"]),
            last_up_tick=doc.get("last_up_tick"),
            last_down_tick=doc.get("last_down_tick"),
        )


@dataclass
class ReplayResult:
    decisions: List[Decision] = field(default_factory=list)
    protections: List[ProtectionRecord] = field(default_factory=list)
    final_state: Dict[str, ServiceState] = field(default_factory=dict)
    last_complete_tick: int = -1


def initial_state(policies: Dict[str, ScalingPolicy]
                  ) -> Dict[str, ServiceState]:
    return {
        svc: ServiceState(
            replicas=max(p.min_replicas, p.min_alive) if p.protected
            else p.min_replicas)
        for svc, p in policies.items()
    }


def decide_tick(policy: ScalingPolicy, state: ServiceState, tick: int,
                metric_value: float, metric_inherited: bool) -> Decision:
    """Compute the decision for one service at one tick."""
    desired = policy.desired_replicas(metric_value)
    before = state.replicas
    trigger = {
        "metric": policy.metric_name,
        "threshold": policy.threshold,
        "raw_value": metric_value,
        "raw_ratio": round(policy.raw_ratio(metric_value), 6),
        "rounding": policy.rounding,
        "rounded_desired": desired,
        "min_replicas": policy.min_replicas,
        "max_replicas": policy.max_replicas,
    }

    if desired > before:
        direction = "up"
    elif desired < before:
        direction = "down"
    else:
        direction = "none"

    suppressed = False
    reason = None
    after = before
    protection_applied = False

    if direction == "up":
        if (state.last_up_tick is not None
                and tick - state.last_up_tick < policy.cooldown_up_ticks):
            suppressed = True
            reason = (f"cooldown_up: last scale-up at tick "
                      f"{state.last_up_tick}, window "
                      f"{policy.cooldown_up_ticks} ticks")
        else:
            after = min(before + policy.max_step_up, desired)
            state.replicas = after
            state.last_up_tick = tick
    elif direction == "down":
        if (state.last_down_tick is not None
                and tick - state.last_down_tick < policy.cooldown_down_ticks):
            suppressed = True
            reason = (f"cooldown_down: last scale-down at tick "
                      f"{state.last_down_tick}, window "
                      f"{policy.cooldown_down_ticks} ticks")
        else:
            after = max(before - policy.max_step_down, desired)
            if policy.protected and after < policy.min_alive:
                after = policy.min_alive
                protection_applied = True
            if after != before:
                state.replicas = after
                state.last_down_tick = tick
            else:
                direction = "none"

    return Decision(
        tick=tick,
        service=policy.service,
        metric_value=metric_value,
        metric_inherited=metric_inherited,
        desired=desired,
        before=before,
        after=after,
        direction=direction,
        suppressed=suppressed,
        suppress_reason=reason,
        protection_applied=protection_applied,
        trigger=trigger,
    )


def protection_record(policy: ScalingPolicy, state: ServiceState, tick: int,
                      metric_value: float) -> ProtectionRecord:
    """Per-tick liveness/capacity entry for a protected service."""
    capacity = state.replicas * policy.threshold
    demand = metric_value
    gap = max(0.0, round(demand - capacity, 6))
    return ProtectionRecord(
        tick=tick,
        service=policy.service,
        replicas=state.replicas,
        min_alive=policy.min_alive,
        protected_ok=state.replicas >= policy.min_alive,
        capacity=round(capacity, 6),
        demand=demand,
        capacity_satisfied=capacity >= demand,
        capacity_gap=gap,
    )


def replay(policies: Dict[str, ScalingPolicy],
           filled: Dict[str, List[FilledMetric]],
           start_tick: int = 0,
           state: Optional[Dict[str, ServiceState]] = None) -> ReplayResult:
    """Replay decisions from start_tick over the filled metric series."""
    if state is None:
        state = initial_state(policies)
    result = ReplayResult()
    ticks = sorted({fm.tick for svc in filled.values() for fm in svc})
    by_service_tick: Dict[str, Dict[int, FilledMetric]] = {
        svc: {fm.tick: fm for fm in series} for svc, series in filled.items()
    }
    for tick in ticks:
        if tick < start_tick:
            continue
        for svc, policy in policies.items():
            fm = by_service_tick[svc][tick]
            decision = decide_tick(policy, state[svc], tick, fm.value,
                                   fm.inherited)
            result.decisions.append(decision)
            if policy.protected:
                result.protections.append(
                    protection_record(policy, state[svc], tick, fm.value))
        result.last_complete_tick = tick
    result.final_state = state
    return result
