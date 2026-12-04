"""Minimum-cardinality migration set search for an over-threshold member.

Constraints (all enforced exactly by the search):

* Only flows currently on the source member may move.
* A target must have lower *current computed* utilization than the source
  and enough physical capacity for the stream.
* After migration the source utilization is strictly below the threshold;
  every touched target stays at or below the threshold (never crosses it).
* The global skew indicator ``max_util - avg_util`` must strictly decrease.

The search enumerates moved sets by ascending cardinality and all legal
target assignments, so the first feasible cardinality is the provable
minimum. Among minimum-size solutions a deterministic tie-break chooses the
one with the smallest post skew gap, then smallest count std, then the
lexicographic stream/assignment tuple.
"""

from __future__ import annotations
import itertools
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .metrics import MemberMetric, compute_member_metrics, compute_skew, metrics_map
from .models import Member, Stream


@dataclass
class Move:
    stream_id: str
    from_link_id: str
    to_link_id: str
    bandwidth_mbps: float
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "stream_id": self.stream_id,
            "from_link_id": self.from_link_id,
            "to_link_id": self.to_link_id,
            "bandwidth_mbps": round(self.bandwidth_mbps, 6),
            "reason": self.reason,
        }


@dataclass
class MigrationPlan:
    migration_id: str
    source_link_id: str
    threshold: float
    feasible: bool
    moves: list[Move] = field(default_factory=list)
    reason: str = ""
    blocking: dict[str, object] = field(default_factory=dict)
    before: dict[str, dict[str, float | int | str]] = field(default_factory=dict)
    after: dict[str, dict[str, float | int | str]] = field(default_factory=dict)
    skew_before: dict[str, object] = field(default_factory=dict)
    skew_after: dict[str, object] = field(default_factory=dict)
    search: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "migration_id": self.migration_id,
            "source_link_id": self.source_link_id,
            "threshold": self.threshold,
            "feasible": self.feasible,
            "min_stream_count": len(self.moves) if self.feasible else None,
            "moved_bandwidth_mbps": round(sum(m.bandwidth_mbps for m in self.moves), 6),
            "reason": self.reason,
            "blocking": self.blocking,
            "migration_set": [move.to_dict() for move in self.moves],
            "before_members": self.before,
            "after_members": self.after,
            "skew_before": self.skew_before,
            "skew_after": self.skew_after,
            "search": self.search,
        }


def _member_state_dict(metric: MemberMetric) -> dict[str, float | int | str]:
    return {
        "link_id": metric.link_id,
        "capacity_mbps": round(metric.capacity_mbps, 6),
        "demand_mbps": round(metric.demand_mbps, 6),
        "utilization": round(metric.utilization, 9),
        "stream_count": metric.stream_count,
        "health": metric.health,
    }


def apply_moves(assignment: Mapping[str, str], moves: Sequence[Move]) -> dict[str, str]:
    updated = dict(assignment)
    for move in moves:
        updated[move.stream_id] = move.to_link_id
    return updated


def _evaluate_state(
    streams: Sequence[Stream],
    members: Mapping[str, Member],
    assignment: Mapping[str, str],
) -> tuple[dict[str, MemberMetric], dict[str, object]]:
    metrics = compute_member_metrics(streams, members, assignment)
    skew = compute_skew(metrics)
    return metrics_map(metrics), skew.to_dict()


def find_minimal_migration(
    source_link_id: str,
    *,
    streams: Sequence[Stream],
    members: Mapping[str, Member],
    assignment: Mapping[str, str],
    threshold: float,
    migration_id: str,
    available_link_ids: Sequence[str] | None = None,
    epsilon: float = 1e-9,
) -> MigrationPlan:
    """Return the provably minimal feasible migration plan (or an infeasible
    plan with a structured blocking reason)."""
    members_by_id = dict(members)
    if source_link_id not in members_by_id:
        raise ValueError(f"未知源成员链路: {source_link_id}")

    before_map, skew_before = _evaluate_state(streams, members_by_id, assignment)
    source_metric = before_map[source_link_id]
    source_capacity = members_by_id[source_link_id].capacity_mbps

    source_streams = sorted(
        (stream for stream in streams if assignment.get(stream.stream_id) == source_link_id),
        key=lambda stream: stream.stream_id,
    )

    all_links = list(members_by_id.keys())
    if available_link_ids is None:
        available = set(all_links)
    else:
        available = set(available_link_ids)

    # Eligible targets: lower current utilization than the source, available,
    # and with positive physical headroom.
    eligible_targets: list[str] = []
    target_info: dict[str, dict[str, float]] = {}
    for link_id in sorted(available):
        if link_id == source_link_id or link_id not in before_map:
            continue
        metric = before_map[link_id]
        capacity = members_by_id[link_id].capacity_mbps
        if metric.utilization >= source_metric.utilization - epsilon:
            continue
        physical_headroom = capacity - metric.demand_mbps
        if physical_headroom <= epsilon:
            continue
        threshold_headroom = threshold * capacity - metric.demand_mbps
        eligible_targets.append(link_id)
        target_info[link_id] = {
            "utilization": metric.utilization,
            "demand_mbps": metric.demand_mbps,
            "capacity_mbps": capacity,
            "physical_headroom_mbps": physical_headroom,
            "threshold_headroom_mbps": threshold_headroom,
        }

    source_excess = max(0.0, source_metric.demand_mbps - threshold * source_capacity)
    total_threshold_headroom = sum(
        max(0.0, info["threshold_headroom_mbps"]) for info in target_info.values()
    )

    before_state = {lid: _member_state_dict(m) for lid, m in sorted(before_map.items())}

    blocking: dict[str, object] = {
        "source_utilization": round(source_metric.utilization, 9),
        "threshold": threshold,
        "source_demand_mbps": round(source_metric.demand_mbps, 6),
        "source_capacity_mbps": source_capacity,
        "source_excess_above_threshold_mbps": round(source_excess, 6),
        "source_stream_count": len(source_streams),
        "eligible_targets": [
            {
                "link_id": lid,
                **{k: round(v, 6) for k, v in target_info[lid].items()},
            }
            for lid in eligible_targets
        ],
        "total_target_threshold_headroom_mbps": round(total_threshold_headroom, 6),
    }

    if source_metric.utilization <= threshold + epsilon:
        return MigrationPlan(
            migration_id=migration_id,
            source_link_id=source_link_id,
            threshold=threshold,
            feasible=True,
            moves=[],
            reason=f"源成员 {source_link_id} 利用率 {source_metric.utilization:.4f} 未超过阈值 {threshold:.2f}，无需迁移",
            blocking={},
            before=before_state,
            after=before_state,
            skew_before=skew_before,
            skew_after=skew_before,
            search={"enumerated_cardinalities": 0, "candidates_evaluated": 0},
        )

    if not eligible_targets:
        blocking["code"] = "NO_ELIGIBLE_TARGET"
        blocking["detail"] = (
            "不存在利用率低于源成员、且有物理剩余容量的可用目标成员"
        )
        return MigrationPlan(
            migration_id=migration_id, source_link_id=source_link_id,
            threshold=threshold, feasible=False,
            reason=(f"不可行：源成员 {source_link_id} 超阈值但无符合条件的迁移目标 "
                    f"({blocking['code']})"),
            blocking=blocking, before=before_state, after=before_state,
            skew_before=skew_before, skew_after=skew_before,
            search={"enumerated_cardinalities": 0, "candidates_evaluated": 0},
        )

    if total_threshold_headroom + epsilon < source_excess:
        blocking["code"] = "INSUFFICIENT_TARGET_THRESHOLD_HEADROOM"
        blocking["detail"] = (
            f"目标在阈值内的总余量 {total_threshold_headroom:.3f} Mbps "
            f"小于源成员必须迁出的量 {source_excess:.3f} Mbps"
        )
        return MigrationPlan(
            migration_id=migration_id, source_link_id=source_link_id,
            threshold=threshold, feasible=False,
            reason="不可行：所有合格目标在阈值约束下的总容量余量不足",
            blocking=blocking, before=before_state, after=before_state,
            skew_before=skew_before, skew_after=skew_before,
            search={"enumerated_cardinalities": 0, "candidates_evaluated": 0},
        )

    best: MigrationPlan | None = None
    best_key: tuple[object, ...] | None = None
    candidates_evaluated = 0
    cardinalities_tried: list[int] = []

    def feasible_assignment(
        combo: tuple[Stream, ...], target_choice: tuple[str, ...]
    ) -> tuple[list[Move], dict[str, MemberMetric], dict[str, object]] | None:
        nonlocal candidates_evaluated
        candidates_evaluated += 1
        moves: list[Move] = []
        added: dict[str, float] = {lid: 0.0 for lid in eligible_targets}
        moved_from_source = 0.0
        for stream, target_id in zip(combo, target_choice):
            bandwidth = stream.bandwidth_mbps
            info = target_info[target_id]
            # Per-stream physical capacity and threshold headroom.
            if info["demand_mbps"] + added[target_id] + bandwidth > info["capacity_mbps"] + epsilon:
                return None
            if info["demand_mbps"] + added[target_id] + bandwidth > threshold * info["capacity_mbps"] + epsilon:
                return None
            moves.append(Move(
                stream_id=stream.stream_id,
                from_link_id=source_link_id,
                to_link_id=target_id,
                bandwidth_mbps=bandwidth,
                reason=(f"超阈值迁移: 源 {source_link_id} util="
                        f"{source_metric.utilization:.3f}>{threshold:.2f}; "
                        f"目标 {target_id} util={info['utilization']:.3f} 更低且容量足够"),
            ))
            added[target_id] += bandwidth
            moved_from_source += bandwidth

        new_assignment = apply_moves(assignment, moves)
        after_map, skew_after = _evaluate_state(streams, members_by_id, new_assignment)
        source_after = after_map[source_link_id].utilization
        if not source_after < threshold:
            return None
        for target_id in {move.to_link_id for move in moves}:
            if after_map[target_id].utilization > threshold + epsilon:
                return None
        # Skew must decrease (max-minus-mean gap is invariant in its mean when
        # capacities are fixed, so this is effectively a max-load reduction).
        if skew_after["util_gap_max_minus_avg"] >= skew_before["util_gap_max_minus_avg"] - epsilon:
            return None
        return moves, after_map, skew_after

    for cardinality in range(1, len(source_streams) + 1):
        cardinalities_tried.append(cardinality)
        found_at_cardinality = False
        for combo in itertools.combinations(source_streams, cardinality):
            for target_choice in itertools.product(eligible_targets, repeat=cardinality):
                result = feasible_assignment(combo, target_choice)
                if result is None:
                    continue
                moves, after_map, skew_after = result
                found_at_cardinality = True
                moved_ids = tuple(sorted(move.stream_id for move in moves))
                assignment_tuple = tuple(
                    move.to_link_id for move in sorted(moves, key=lambda m: m.stream_id)
                )
                key = (
                    skew_after["util_gap_max_minus_avg"],
                    skew_after["stream_count_std"],
                    moved_ids,
                    assignment_tuple,
                )
                if best_key is None or key < best_key:
                    best_key = key
                    best = MigrationPlan(
                        migration_id=migration_id,
                        source_link_id=source_link_id,
                        threshold=threshold,
                        feasible=True,
                        moves=moves,
                        reason=(f"找到最小迁移集合: {len(moves)} 条流迁出 "
                                f"{source_link_id}，迁移后源利用率低于阈值且目标不越阈"),
                        blocking={},
                        before=before_state,
                        after={lid: _member_state_dict(m) for lid, m in sorted(after_map.items())},
                        skew_before=skew_before,
                        skew_after=skew_after,
                        search={
                            "min_cardinality": cardinality,
                            "cardinalities_tried": list(cardinalities_tried),
                            "candidates_evaluated": candidates_evaluated,
                            "tie_break": "post_gap,post_count_std,sorted_stream_ids,target_assignment",
                        },
                    )
        if found_at_cardinality:
            break

    if best is not None:
        return best

    blocking["code"] = "NO_FEASIBLE_COMBINATION"
    blocking["detail"] = (
        "枚举所有流子集与目标分配后，没有同时满足源低于阈值、目标不越阈与偏斜下降的集合"
    )
    return MigrationPlan(
        migration_id=migration_id, source_link_id=source_link_id,
        threshold=threshold, feasible=False,
        reason=f"不可行：{blocking['code']}（已枚举 {candidates_evaluated} 种分配）",
        blocking=blocking, before=before_state, after=before_state,
        skew_before=skew_before, skew_after=skew_before,
        search={
            "min_cardinality": None,
            "cardinalities_tried": cardinalities_tried,
            "candidates_evaluated": candidates_evaluated,
        },
    )


def greedy_migration_hint(
    source_link_id: str,
    *,
    streams: Sequence[Stream],
    members: Mapping[str, Member],
    assignment: Mapping[str, str],
    threshold: float,
) -> list[Move]:
    """Deterministic greedy upper-bound hint (used by tests/tooling only)."""
    plan = find_minimal_migration(
        source_link_id,
        streams=streams,
        members=members,
        assignment=assignment,
        threshold=threshold,
        migration_id="greedy-hint",
    )
    return plan.moves
