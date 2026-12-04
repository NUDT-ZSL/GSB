"""Weight normalization and degenerate-influence diagnostics."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping, Sequence

import numpy as np

from .constants import (
    ACTION_BIND_POSE,
    ACTION_FALLBACK,
    ACTION_NORMALIZED,
    ACTION_SANITIZED,
    E_WEIGHT_MISSING_JOINT,
    E_WEIGHT_NEGATIVE,
    E_WEIGHT_NONFINITE,
    E_WEIGHT_ZERO_SUM,
    REASON_ORDER,
)


@dataclass
class DegenerateVertex:
    vertex: int
    reason_codes: list[str]
    raw_sum: float
    applied_sum: float
    raw_weights: list[tuple[str, float]]
    invalid_joints: list[str]
    negative_joints: list[str]
    fallback_joints: dict[str, str | None]
    action: str
    deformable: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "vertex": int(self.vertex),
            "reason_codes": list(self.reason_codes),
            "raw_sum": float(self.raw_sum),
            "applied_sum": float(self.applied_sum),
            "raw_weights": [[bone, float(w)] for bone, w in self.raw_weights],
            "invalid_joints": list(self.invalid_joints),
            "negative_joints": list(self.negative_joints),
            "fallback_joints": {k: v for k, v in self.fallback_joints.items()},
            "action": self.action,
            "deformable": bool(self.deformable),
        }


@dataclass
class WeightNormalizationResult:
    vertex_count: int
    normalized_weights: list[list[tuple[str, float]]]
    raw_sums: np.ndarray
    scale_factors: np.ndarray
    applied_sums: np.ndarray
    reason_codes: list[list[str]]
    flagged: np.ndarray
    deformable: np.ndarray
    metrics_eligible: np.ndarray
    fallback_used: np.ndarray
    bind_pose_mask: np.ndarray
    degenerate_vertices: list[DegenerateVertex] = field(default_factory=list)

    def normalized_weight_sum(self, index: int) -> float:
        return float(sum(w for _, w in self.normalized_weights[int(index)]))

    @property
    def degenerate_indices(self) -> list[int]:
        return [entry.vertex for entry in self.degenerate_vertices]

    def reason_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for reasons in self.reason_codes:
            for reason in reasons:
                counts[reason] = counts.get(reason, 0) + 1
        return counts


def _ordered_reasons(reasons: set[str]) -> list[str]:
    return [reason for reason in REASON_ORDER if reason in reasons]


def normalize_weight_table(
    raw_weights: Sequence[Sequence[tuple[str, float]]],
    valid_joints: Iterable[str],
    fallback_map: Mapping[str, str | None] | None = None,
    eps: float = 1e-12,
) -> WeightNormalizationResult:
    """Normalize per-vertex influences and classify degenerate vertices.

    Repair policy
    -------------
    An influence that names a joint removed from the hierarchy is reassigned
    to ``fallback_map[joint]`` when an explicit, valid fallback exists.
    Otherwise its weight is redistributed proportionally over the vertex's
    remaining valid influences.  Negative and non-finite influences are
    dropped.  A vertex with no valid positive influence left stays at its
    bind pose.  Repaired vertices remain in the deformed mesh but are excluded
    from collapse-metric eligibility.
    """
    valid = set(str(name) for name in valid_joints)
    fallback_map = dict(fallback_map or {})
    count = len(raw_weights)

    normalized: list[list[tuple[str, float]]] = []
    raw_sums = np.zeros(count, dtype=float)
    scale_factors = np.zeros(count, dtype=float)
    applied_sums = np.zeros(count, dtype=float)
    reason_codes: list[list[str]] = []
    flagged = np.zeros(count, dtype=bool)
    deformable = np.zeros(count, dtype=bool)
    metrics_eligible = np.zeros(count, dtype=bool)
    fallback_used = np.zeros(count, dtype=bool)
    bind_pose_mask = np.zeros(count, dtype=bool)
    degenerate: list[DegenerateVertex] = []

    for vertex, influences in enumerate(raw_weights):
        reasons: set[str] = set()
        finite_weights: list[tuple[str, float]] = []
        missing_joints: list[str] = []
        negative_joints: list[str] = []
        nonfinite_joints: list[str] = []

        for bone, weight in influences:
            bone = str(bone)
            value = float(weight)
            if not math.isfinite(value):
                reasons.add(E_WEIGHT_NONFINITE)
                nonfinite_joints.append(bone)
                continue
            finite_weights.append((bone, value))
            if value < 0.0:
                reasons.add(E_WEIGHT_NEGATIVE)
                negative_joints.append(bone)
            if bone not in valid:
                reasons.add(E_WEIGHT_MISSING_JOINT)
                missing_joints.append(bone)

        raw_sum = float(sum(value for _, value in finite_weights))
        raw_sums[vertex] = raw_sum
        if raw_sum > eps:
            scale_factors[vertex] = 1.0 / raw_sum

        has_positive = any(value > eps for _, value in finite_weights)
        if not has_positive or raw_sum <= eps:
            reasons.add(E_WEIGHT_ZERO_SUM)

        valid_acc: dict[str, float] = {}
        unresolved_missing = 0.0
        for bone, value in finite_weights:
            if value <= eps:
                continue
            if bone in valid:
                valid_acc[bone] = valid_acc.get(bone, 0.0) + value
                continue
            target = fallback_map.get(bone)
            if target in valid:
                valid_acc[target] = valid_acc.get(target, 0.0) + value
                fallback_used[vertex] = True
            else:
                unresolved_missing += value

        valid_total = float(sum(valid_acc.values()))
        if unresolved_missing > eps and valid_total > eps:
            # No explicit fallback was available: spread the orphaned weight
            # over the surviving indices in proportion to their current value.
            for bone, value in list(valid_acc.items()):
                valid_acc[bone] = value + unresolved_missing * (value / valid_total)
            fallback_used[vertex] = True
            valid_total += unresolved_missing

        if valid_total > eps:
            normalized_weights = [
                (bone, float(value / valid_total))
                for bone, value in valid_acc.items()
                if value > eps
            ]
            applied_sums[vertex] = valid_total
            deformable[vertex] = True
            if missing_joints:
                action = ACTION_FALLBACK
                if negative_joints or nonfinite_joints:
                    action = "fallback+sanitized"
            elif negative_joints or nonfinite_joints:
                action = ACTION_SANITIZED
            else:
                action = ACTION_NORMALIZED
        else:
            normalized_weights = []
            applied_sums[vertex] = 0.0
            action = ACTION_BIND_POSE
            bind_pose_mask[vertex] = True

        ordered = _ordered_reasons(reasons)
        normalized.append(normalized_weights)
        reason_codes.append(ordered)
        if ordered:
            flagged[vertex] = True
            degenerate.append(
                DegenerateVertex(
                    vertex=vertex,
                    reason_codes=ordered,
                    raw_sum=raw_sum,
                    applied_sum=float(applied_sums[vertex]),
                    raw_weights=[(bone, float(w)) for bone, w in influences],
                    invalid_joints=missing_joints,
                    negative_joints=negative_joints,
                    fallback_joints={joint: fallback_map.get(joint) for joint in missing_joints},
                    action=action,
                    deformable=bool(deformable[vertex]),
                )
            )

        metrics_eligible[vertex] = bool(deformable[vertex] and not ordered)

    return WeightNormalizationResult(
        vertex_count=count,
        normalized_weights=normalized,
        raw_sums=raw_sums,
        scale_factors=scale_factors,
        applied_sums=applied_sums,
        reason_codes=reason_codes,
        flagged=flagged,
        deformable=deformable,
        metrics_eligible=metrics_eligible,
        fallback_used=fallback_used,
        bind_pose_mask=bind_pose_mask,
        degenerate_vertices=degenerate,
    )


def strict_degenerate_exclusion(result: WeightNormalizationResult) -> WeightNormalizationResult:
    """Return a copy where every flagged vertex is frozen at bind pose.

    The repair weights remain available in ``result``; this helper implements
    the literal "degenerate vertices do not participate in deformation"
    policy for callers that prefer it over the default repair policy.
    """
    normalized = [
        [] if bool(result.flagged[i]) else list(result.normalized_weights[i])
        for i in range(result.vertex_count)
    ]
    deformable = result.deformable & ~result.flagged
    bind_pose = result.bind_pose_mask | result.flagged
    applied = result.applied_sums.copy()
    applied[result.flagged] = 0.0
    return replace(
        result,
        normalized_weights=normalized,
        applied_sums=applied,
        deformable=deformable,
        bind_pose_mask=bind_pose,
    )

