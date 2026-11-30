"""Overlap detection, deterministic arbitration, and effective-table selection."""

from __future__ import annotations

from dataclasses import dataclass, field

from .compiler import FlowEntry
from .intervals import MatchBox


@dataclass
class Conflict:
    conflict_id: str
    left_flow_id: str
    right_flow_id: str
    left_policy_id: str
    right_policy_id: str
    left_priority: int
    right_priority: int
    overlap: MatchBox
    kind: str
    status: str = "detected"
    winner_flow_id: str | None = None
    loser_flow_id: str | None = None
    basis: str = ""

    def to_dict(self) -> dict:
        result = {
            "conflict_id": self.conflict_id,
            "classification": self.kind,
            "status": self.status,
            "left": {
                "flow_id": self.left_flow_id,
                "policy_id": self.left_policy_id,
                "priority": self.left_priority,
            },
            "right": {
                "flow_id": self.right_flow_id,
                "policy_id": self.right_policy_id,
                "priority": self.right_priority,
            },
            "overlap": self.overlap.to_dict(),
        }
        if self.winner_flow_id:
            result["winning_flow_id"] = self.winner_flow_id
        if self.loser_flow_id:
            result["eliminated_flow_id"] = self.loser_flow_id
        if self.basis:
            result["resolution_basis"] = self.basis
        return result


@dataclass
class Resolution:
    resolution_id: str
    conflict_id: str
    resolution_type: str
    winner: FlowEntry
    loser: FlowEntry
    overlap: MatchBox
    basis: dict
    affected_policies: list[str]
    effect: str

    def to_dict(self) -> dict:
        return {
            "resolution_id": self.resolution_id,
            "conflict_id": self.conflict_id,
            "resolution_type": self.resolution_type,
            "winner": {
                "flow_id": self.winner.flow_id,
                "policy_id": self.winner.policy_id,
                "priority": self.winner.priority,
                "decision_key": self.winner.decision_key,
                "action": self.winner.action,
            },
            "loser": {
                "flow_id": self.loser.flow_id,
                "policy_id": self.loser.policy_id,
                "priority": self.loser.priority,
                "decision_key": self.loser.decision_key,
                "action": self.loser.action,
            },
            "overlap": self.overlap.to_dict(),
            "winner_basis": self.basis,
            "affected_policies": self.affected_policies,
            "effect": self.effect,
        }


@dataclass
class ConflictResult:
    conflicts: list[Conflict]
    resolutions: list[Resolution]
    effective_flows: list[FlowEntry]
    removed_flow_ids: set[str]
    audit: dict = field(default_factory=dict)

    @property
    def pending_conflicts(self) -> list[Conflict]:
        return [item for item in self.conflicts if item.status == "pending_review"]


def _arbitration_key(
    flow: FlowEntry, action_order: tuple[str, ...]
) -> tuple[int, str, int, str, int]:
    action_rank = (
        action_order.index(flow.action) if flow.action in action_order else len(action_order)
    )
    return (
        flow.priority,
        flow.decision_key,
        action_rank,
        flow.flow_id,
        flow.expansion_index,
    )


def _pair_conflict_id(index: int) -> str:
    return f"C{index:04d}"


def _resolution_id(index: int) -> str:
    return f"R{index:04d}"


def detect_and_resolve(
    flows: list[FlowEntry],
    action_order: tuple[str, ...] = ("deny", "allow"),
) -> ConflictResult:
    ordered = sorted(flows, key=lambda flow: flow.precedence)
    conflicts: list[Conflict] = []
    conflict_number = 1
    for index, left in enumerate(ordered):
        for right in ordered[index + 1 :]:
            overlap = left.match.intersect(right.match)
            if overlap is None:
                continue
            if left.priority != right.priority:
                higher, lower = (
                    (left, right) if left.priority < right.priority else (right, left)
                )
                kind = (
                    "full_shadow"
                    if higher.match.contains(lower.match)
                    else "partial_overlap"
                )
            else:
                kind = "partial_overlap"
            conflicts.append(
                Conflict(
                    conflict_id=_pair_conflict_id(conflict_number),
                    left_flow_id=left.flow_id,
                    right_flow_id=right.flow_id,
                    left_policy_id=left.policy_id,
                    right_policy_id=right.policy_id,
                    left_priority=left.priority,
                    right_priority=right.priority,
                    overlap=overlap,
                    kind=kind,
                )
            )
            conflict_number += 1

    by_flow_id = {flow.flow_id: flow for flow in ordered}
    removed: set[str] = set()
    resolutions: list[Resolution] = []
    resolution_number = 1

    same_priority = [
        conflict
        for conflict in conflicts
        if conflict.left_priority == conflict.right_priority
    ]
    for conflict in same_priority:
        left = by_flow_id[conflict.left_flow_id]
        right = by_flow_id[conflict.right_flow_id]
        if _arbitration_key(left, action_order) <= _arbitration_key(right, action_order):
            winner, loser = left, right
        else:
            winner, loser = right, left
        conflict.status = "resolved_same_priority"
        conflict.winner_flow_id = winner.flow_id
        conflict.loser_flow_id = loser.flow_id
        conflict.basis = (
            "same priority; lexicographically smaller decision key wins, "
            "then configured action order, then flow id"
        )
        removed.add(loser.flow_id)
        resolutions.append(
            Resolution(
                resolution_id=_resolution_id(resolution_number),
                conflict_id=conflict.conflict_id,
                resolution_type="same_priority_tie_break",
                winner=winner,
                loser=loser,
                overlap=conflict.overlap,
                basis={
                    "priority": winner.priority,
                    "winner_decision_key": winner.decision_key,
                    "loser_decision_key": loser.decision_key,
                    "action_order": list(action_order),
                    "winner_action": winner.action,
                    "loser_action": loser.action,
                },
                affected_policies=sorted({winner.policy_id, loser.policy_id}),
                effect="loser removed from the effective flow table",
            )
        )
        resolution_number += 1

    full_shadows = [
        conflict for conflict in conflicts if conflict.kind == "full_shadow"
    ]
    full_shadows.sort(
        key=lambda conflict: (
            min(conflict.left_priority, conflict.right_priority),
            conflict.conflict_id,
        )
    )
    for conflict in full_shadows:
        left = by_flow_id[conflict.left_flow_id]
        right = by_flow_id[conflict.right_flow_id]
        higher, lower = (
            (left, right) if left.priority < right.priority else (right, left)
        )
        if higher.flow_id in removed or lower.flow_id in removed:
            conflict.status = "moot_after_other_resolution"
            continue
        removed.add(lower.flow_id)
        conflict.status = "resolved_priority_shadow"
        conflict.winner_flow_id = higher.flow_id
        conflict.loser_flow_id = lower.flow_id
        conflict.basis = "lower numeric priority value completely covers the other entry"
        resolutions.append(
            Resolution(
                resolution_id=_resolution_id(resolution_number),
                conflict_id=conflict.conflict_id,
                resolution_type="priority_full_shadow",
                winner=higher,
                loser=lower,
                overlap=conflict.overlap,
                basis={
                    "winner_priority": higher.priority,
                    "loser_priority": lower.priority,
                    "reason": "higher precedence match domain fully covers loser",
                },
                affected_policies=sorted({higher.policy_id, lower.policy_id}),
                effect="shadowed lower-priority entry removed from effective table",
            )
        )
        resolution_number += 1

    for conflict in conflicts:
        if conflict.kind != "partial_overlap":
            continue
        if conflict.left_priority == conflict.right_priority:
            continue
        left = by_flow_id[conflict.left_flow_id]
        right = by_flow_id[conflict.right_flow_id]
        if left.flow_id in removed or right.flow_id in removed:
            conflict.status = "moot_after_other_resolution"
            continue
        higher, lower = (
            (left, right) if left.priority < right.priority else (right, left)
        )
        conflict.status = "pending_review"
        conflict.winner_flow_id = higher.flow_id
        conflict.loser_flow_id = None
        conflict.basis = (
            "partial overlap; higher priority wins only the intersection and the "
            "remaining lower-priority match domain stays effective"
        )

    effective = [flow for flow in ordered if flow.flow_id not in removed]
    effective.sort(key=lambda flow: flow.precedence)

    survivor_full_shadow: list[tuple[str, str]] = []
    survivor_same_priority: list[tuple[str, str]] = []
    survivor_partial: list[tuple[str, str]] = []
    for index, left in enumerate(effective):
        for right in effective[index + 1 :]:
            overlap = left.match.intersect(right.match)
            if overlap is None:
                continue
            if left.priority == right.priority:
                survivor_same_priority.append((left.flow_id, right.flow_id))
            else:
                higher, lower = (
                    (left, right) if left.priority < right.priority else (right, left)
                )
                if higher.match.contains(lower.match):
                    survivor_full_shadow.append((higher.flow_id, lower.flow_id))
                else:
                    survivor_partial.append((left.flow_id, right.flow_id))

    audit = {
        "compiled_flow_count": len(ordered),
        "effective_flow_count": len(effective),
        "removed_flow_count": len(removed),
        "conflict_count": len(conflicts),
        "full_shadow_conflict_count": sum(
            1 for item in conflicts if item.kind == "full_shadow"
        ),
        "partial_overlap_conflict_count": sum(
            1 for item in conflicts if item.kind == "partial_overlap"
        ),
        "resolved_same_priority_count": sum(
            1 for item in conflicts if item.status == "resolved_same_priority"
        ),
        "resolved_priority_shadow_count": sum(
            1 for item in conflicts if item.status == "resolved_priority_shadow"
        ),
        "pending_review_count": sum(
            1 for item in conflicts if item.status == "pending_review"
        ),
        "effective_full_shadow_pairs": [
            {"higher_flow_id": higher, "lower_flow_id": lower}
            for higher, lower in survivor_full_shadow
        ],
        "effective_same_priority_pairs": [
            {"left_flow_id": left, "right_flow_id": right}
            for left, right in survivor_same_priority
        ],
        "effective_pending_partial_pairs": [
            {"left_flow_id": left, "right_flow_id": right}
            for left, right in survivor_partial
        ],
        "effective_table_has_full_shadow_conflict": bool(survivor_full_shadow),
        "effective_table_has_same_priority_conflict": bool(survivor_same_priority),
    }
    return ConflictResult(conflicts, resolutions, effective, removed, audit)

