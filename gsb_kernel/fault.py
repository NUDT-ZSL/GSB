"""Member fault remapping and recovery-hold policy.

On a fault event the flows currently on the failed member are re-partitioned
over the remaining *available* members using health-weighted weights
(configured ``weight * health_factor``). Each stream keeps its original
five-tuple hash value; only the interval partition changes, which makes the
remap deterministic and independently reproducible.

A recovery event never moves flows back: the recovered link is marked
``pending_return`` and the ledger records a ``recovery_hold`` decision.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .hashcore import build_intervals, hash_fields
from .models import AppConfig, FaultEvent, Member, Stream

FAULT_RULE = "health_weighted_interval:fnv1a64-gsb-v1"
INITIAL_RULE = "weighted_interval:fnv1a64-gsb-v1"


@dataclass
class Switch:
    stream_id: str
    from_link_id: str
    to_link_id: str | None
    hash_value: int
    reason: str
    rule: str = FAULT_RULE
    detail: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "stream_id": self.stream_id,
            "from_link_id": self.from_link_id,
            "to_link_id": self.to_link_id,
            "hash_value": self.hash_value,
            "reason": self.reason,
            "rule": self.rule,
            "detail": self.detail,
        }


def effective_weights(
    members: Mapping[str, Member],
    runtime_health: Mapping[str, str],
    health_factor: Mapping[str, float],
    link_ids: Sequence[str],
) -> list[float]:
    weights: list[float] = []
    for link_id in link_ids:
        member = members[link_id]
        health = runtime_health.get(link_id, member.health)
        factor = float(health_factor.get(health, 1.0))
        weights.append(max(0.0, float(member.weight) * factor))
    return weights


def plan_fault_remap(
    event: FaultEvent,
    *,
    streams: Sequence[Stream],
    members: Mapping[str, Member],
    assignment: Mapping[str, str],
    runtime_health: Mapping[str, str],
    config: AppConfig,
) -> list[Switch]:
    """Compute the deterministic remap switches for one fault event."""
    seed = config.seed
    streams_by_id = {stream.stream_id: stream for stream in streams}
    affected_ids = sorted(
        (sid for sid, owner in assignment.items() if owner == event.link_id),
        key=lambda sid: sid,
    )
    if not affected_ids:
        return []

    available_ids = sorted(
        link_id
        for link_id in members
        if runtime_health.get(link_id, members[link_id].health) != "down"
        and link_id != event.link_id
    )
    # The faulted link itself is down by the time we plan.
    if event.link_id in available_ids:
        available_ids.remove(event.link_id)

    reason_base = (
        f"故障事件 {event.event_id}: 成员 {event.link_id} 判定不可用"
        f"（{event.reason or '无附加原因'}），按剩余可用成员健康权重重新映射"
    )

    if not available_ids:
        return [
            Switch(
                stream_id=sid,
                from_link_id=event.link_id,
                to_link_id=None,
                hash_value=hash_fields(
                    seed,
                    streams_by_id[sid].protocol,
                    streams_by_id[sid].src_ip,
                    streams_by_id[sid].src_port,
                    streams_by_id[sid].dst_ip,
                    streams_by_id[sid].dst_port,
                ),
                reason=reason_base + "；但无剩余可用成员，流标记为映射池耗尽",
                detail={"available_links": []},
            )
            for sid in affected_ids
            if sid in streams_by_id
        ]

    weights = effective_weights(
        members, runtime_health, config.health_factor, available_ids
    )
    interval_plan = build_intervals(available_ids, weights)

    switches: list[Switch] = []
    for sid in affected_ids:
        stream = streams_by_id.get(sid)
        if stream is None:
            continue
        hash_value = hash_fields(
            seed,
            stream.protocol,
            stream.src_ip,
            stream.src_port,
            stream.dst_ip,
            stream.dst_port,
        )
        new_link = interval_plan.owner(hash_value)
        switches.append(
            Switch(
                stream_id=sid,
                from_link_id=event.link_id,
                to_link_id=new_link,
                hash_value=hash_value,
                reason=(
                    f"{reason_base}；hash={hash_value} 落入 "
                    f"{new_link} 的健康权重区间 "
                    f"[{interval_plan.interval_of(new_link)[0]}, "
                    f"{interval_plan.interval_of(new_link)[1]})"
                ),
                detail={
                    "available_links": available_ids,
                    "effective_weights": {
                        lid: round(w, 6) for lid, w in zip(available_ids, weights)
                    },
                    "interval": {
                        "start": interval_plan.interval_of(new_link)[0],
                        "end": interval_plan.interval_of(new_link)[1],
                    },
                    "event_ts": event.ts,
                },
            )
        )
    return switches
