"""Per-member utilization and cross-member hash-distribution skew."""

from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Mapping, Sequence

from .models import Member, Stream


@dataclass
class MemberMetric:
    link_id: str
    capacity_mbps: float
    demand_mbps: float
    utilization: float
    stream_count: int
    health: str
    weight: float
    observed_util: float

    def to_dict(self) -> dict[str, float | int | str]:
        return asdict(self)


@dataclass
class SkewSummary:
    member_count: int
    total_demand_mbps: float
    total_capacity_mbps: float
    avg_utilization: float
    max_utilization: float
    min_utilization: float
    util_gap_max_minus_avg: float
    stream_count_mean: float
    stream_count_std: float
    distribution: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def compute_member_metrics(
    streams: Sequence[Stream],
    members: Sequence[Member] | Mapping[str, Member],
    assignment: Mapping[str, str],
) -> list[MemberMetric]:
    """Compute demand-driven utilization for every registered member.

    ``assignment`` maps ``stream_id -> current link_id``. Every member is
    reported even when it hosts zero flows.
    """
    if isinstance(members, Mapping):
        members_by_id = dict(members)
        ordered_ids = sorted(members_by_id)
    else:
        members_by_id = {member.link_id: member for member in members}
        ordered_ids = [member.link_id for member in members]

    demand: dict[str, float] = {link_id: 0.0 for link_id in ordered_ids}
    counts: dict[str, int] = {link_id: 0 for link_id in ordered_ids}
    streams_by_id = {stream.stream_id: stream for stream in streams}

    for stream_id, link_id in assignment.items():
        if link_id not in demand:
            # Assignment references a member that failed validation/loading;
            # keep the bookkeeping visible instead of silently dropping.
            demand[link_id] = 0.0
            counts[link_id] = 0
            ordered_ids.append(link_id)
            members_by_id.setdefault(
                link_id,
                Member(link_id=link_id, capacity_mbps=0.0, observed_util=0.0,
                       health="down", weight=1.0),
            )
        stream = streams_by_id.get(stream_id)
        bandwidth = stream.bandwidth_mbps if stream is not None else 0.0
        demand[link_id] += bandwidth
        counts[link_id] += 1

    metrics: list[MemberMetric] = []
    for link_id in ordered_ids:
        member = members_by_id[link_id]
        capacity = member.capacity_mbps if member.capacity_mbps > 0 else 0.0
        utilization = (demand[link_id] / capacity) if capacity > 0 else float("inf")
        metrics.append(
            MemberMetric(
                link_id=link_id,
                capacity_mbps=member.capacity_mbps,
                demand_mbps=round(demand[link_id], 9),
                utilization=utilization,
                stream_count=counts[link_id],
                health=member.health,
                weight=member.weight,
                observed_util=member.observed_util,
            )
        )
    return metrics


def compute_skew(metrics: Sequence[MemberMetric]) -> SkewSummary:
    """Two skew indicators: max-vs-mean utilization gap and population
    standard deviation of per-member stream counts."""
    utils = [metric.utilization for metric in metrics]
    counts = [metric.stream_count for metric in metrics]
    member_count = len(metrics)
    avg_util = sum(utils) / member_count if member_count else 0.0
    max_util = max(utils) if utils else 0.0
    min_util = min(utils) if utils else 0.0
    count_mean = sum(counts) / member_count if member_count else 0.0
    if member_count:
        variance = sum((count - count_mean) ** 2 for count in counts) / member_count
        count_std = math.sqrt(variance)
    else:
        count_std = 0.0
    total_demand = sum(metric.demand_mbps for metric in metrics)
    total_capacity = sum(metric.capacity_mbps for metric in metrics)
    distribution = {metric.link_id: metric.stream_count for metric in metrics}
    return SkewSummary(
        member_count=member_count,
        total_demand_mbps=round(total_demand, 9),
        total_capacity_mbps=round(total_capacity, 9),
        avg_utilization=avg_util,
        max_utilization=max_util,
        min_utilization=min_util,
        util_gap_max_minus_avg=max_util - avg_util,
        stream_count_mean=count_mean,
        stream_count_std=count_std,
        distribution=distribution,
    )


def metrics_map(metrics: Sequence[MemberMetric]) -> dict[str, MemberMetric]:
    return {metric.link_id: metric for metric in metrics}
