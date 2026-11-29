"""Incremental recompute after declaration/threshold changes.

Given the old normalized policies, the new ones and the old replay, derive
the earliest tick per service whose decision inputs changed, recompute only
from that tick onward (seeding engine state from the old replay), then
compare the merged incremental result against a from-scratch full recompute
tick by tick. Any divergence is reported with the first mismatching tick
and both sides; agreement yields an explicit consistency confirmation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .engine import ReplayResult, ServiceState, replay
from .model import Decision, FilledMetric, ScalingPolicy

# Fields that only influence the desired-replicas computation.
_DESIRED_FIELDS = ("min_replicas", "max_replicas", "threshold", "rounding",
                   "metric_name")
# Fields consulted only when a scale attempt happens.
_EVENT_FIELDS = ("cooldown_up_ticks", "cooldown_down_ticks", "max_step_up",
                 "max_step_down", "protected", "min_alive")


def affected_tick(service: str, old: ScalingPolicy, new: ScalingPolicy,
                  series: List[FilledMetric],
                  old_decisions: List[Decision]) -> Optional[int]:
    """Earliest tick whose decision may differ between old and new policy.

    Returns None when the service is provably unaffected.
    """
    desired_changed = any(getattr(old, f) != getattr(new, f)
                          for f in _DESIRED_FIELDS)
    event_changed = any(getattr(old, f) != getattr(new, f)
                        for f in _EVENT_FIELDS)
    if not desired_changed and not event_changed:
        return None
    if desired_changed:
        for fm in series:
            if old.desired_replicas(fm.value) != new.desired_replicas(
                    fm.value):
                return fm.tick
        # Desired identical across all ticks; limits/rounding changed but
        # never bind, so only event semantics may diverge.
    if event_changed or desired_changed:
        for dec in old_decisions:
            if dec.service == service and dec.direction != "none":
                return dec.tick
        # No scale attempt ever happened: nothing can diverge.
        return None
    return None


def _state_before(old_result: ReplayResult,
                  policies: Dict[str, ScalingPolicy],
                  tick: int) -> Dict[str, ServiceState]:
    """Reconstruct per-service engine state just before `tick`."""
    state = {
        svc: ServiceState(
            replicas=max(p.min_replicas, p.min_alive) if p.protected
            else p.min_replicas)
        for svc, p in policies.items()
    }
    for dec in old_result.decisions:
        if dec.tick >= tick:
            break
        svc_state = state[dec.service]
        if dec.direction == "up" and not dec.suppressed:
            svc_state.replicas = dec.after
            svc_state.last_up_tick = dec.tick
        elif dec.direction == "down" and not dec.suppressed:
            svc_state.replicas = dec.after
            svc_state.last_down_tick = dec.tick
    return state


def incremental_recompute(old_policies: Dict[str, ScalingPolicy],
                          new_policies: Dict[str, ScalingPolicy],
                          filled: Dict[str, List[FilledMetric]],
                          old_result: ReplayResult) -> Dict[str, Any]:
    """Recompute only affected ticks and merge with the old replay."""
    start_ticks: List[int] = []
    per_service: Dict[str, Optional[int]] = {}
    for svc, new_policy in new_policies.items():
        old_policy = old_policies.get(svc)
        if old_policy is None:
            per_service[svc] = 0
            start_ticks.append(0)
            continue
        tick = affected_tick(svc, old_policy, new_policy, filled[svc],
                             old_result.decisions)
        per_service[svc] = tick
        if tick is not None:
            start_ticks.append(tick)
    if not start_ticks:
        return {"affected": per_service, "result": old_result,
                "recomputed_ticks": 0}
    start = min(start_ticks)
    seed = _state_before(old_result, old_policies, start)
    tail = replay(new_policies, filled, start_tick=start, state=seed)
    merged = ReplayResult(
        decisions=[d for d in old_result.decisions if d.tick < start]
        + tail.decisions,
        protections=[p for p in old_result.protections if p.tick < start]
        + tail.protections,
        final_state=tail.final_state,
        last_complete_tick=tail.last_complete_tick,
    )
    return {"affected": per_service, "result": merged,
            "recomputed_ticks": len({d.tick for d in tail.decisions})}


def compare_results(incremental: ReplayResult, full: ReplayResult
                    ) -> Dict[str, Any]:
    """Tick-by-tick comparison of decisions and protection lists."""
    inc_dec = {(d.tick, d.service): d for d in incremental.decisions}
    full_dec = {(d.tick, d.service): d for d in full.decisions}
    for key in sorted(full_dec):
        a = inc_dec.get(key)
        b = full_dec[key]
        if a is None or (a.after, a.direction, a.suppressed) != (
                b.after, b.direction, b.suppressed):
            return {
                "consistent": False,
                "first_mismatch_tick": key[0],
                "service": key[1],
                "incremental": a.to_dict() if a else None,
                "full": b.to_dict(),
            }
    inc_prot = {(p.tick, p.service): p for p in incremental.protections}
    full_prot = {(p.tick, p.service): p for p in full.protections}
    for key in sorted(full_prot):
        a = inc_prot.get(key)
        b = full_prot[key]
        if a is None or (a.replicas, a.capacity_satisfied, a.capacity_gap) != (
                b.replicas, b.capacity_satisfied, b.capacity_gap):
            return {
                "consistent": False,
                "first_mismatch_tick": key[0],
                "service": key[1],
                "incremental": a.to_dict() if a else None,
                "full": b.to_dict(),
            }
    return {
        "consistent": True,
        "confirmation": (f"incremental recompute matches full recompute "
                         f"across {len(full_dec)} decisions and "
                         f"{len(full_prot)} protection records"),
    }
