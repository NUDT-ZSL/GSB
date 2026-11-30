from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable


VALID_PREFERENCE_LABELS = {"A", "B"}


@dataclass(frozen=True)
class Annotation:
    annotation_id: str
    pair_id: str
    fault_id: str
    candidate_a: str
    candidate_b: str
    preferred: str
    confidence: float
    annotator_id: str
    timestamp: datetime

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Annotation":
        label = value.get("preferred")
        if label not in VALID_PREFERENCE_LABELS:
            raise ValueError(
                f"标注 {value.get('annotation_id')} 的偏好标签非法: {label!r}，仅允许 A/B"
            )
        confidence = float(value.get("confidence", 0.0))
        if not 0.0 <= confidence <= 1.0:
            raise ValueError(
                f"标注 {value.get('annotation_id')} 的 confidence 必须在 [0, 1]"
            )
        return cls(
            annotation_id=str(value["annotation_id"]),
            pair_id=str(value["pair_id"]),
            fault_id=str(value["fault_id"]),
            candidate_a=str(value["candidate_a"]),
            candidate_b=str(value["candidate_b"]),
            preferred=label,
            confidence=confidence,
            annotator_id=str(value.get("annotator_id", "unknown")),
            timestamp=datetime.fromisoformat(str(value["timestamp"])),
        )

    @property
    def preferred_candidate(self) -> str:
        return self.candidate_a if self.preferred == "A" else self.candidate_b

    @property
    def rejected_candidate(self) -> str:
        return self.candidate_b if self.preferred == "A" else self.candidate_a


@dataclass(frozen=True)
class ResolvedPair:
    pair_id: str
    fault_id: str
    candidate_a: str
    candidate_b: str
    preferred: str
    preferred_candidate: str
    rejected_candidate: str
    annotation_count: int
    had_conflict: bool
    weighted_support: dict[str, float]
    resolution: str
    source_annotation_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pair_id": self.pair_id,
            "fault_id": self.fault_id,
            "candidate_a": self.candidate_a,
            "candidate_b": self.candidate_b,
            "preferred": self.preferred,
            "preferred_candidate": self.preferred_candidate,
            "rejected_candidate": self.rejected_candidate,
            "annotation_count": self.annotation_count,
            "had_conflict": self.had_conflict,
            "weighted_support": self.weighted_support,
            "resolution": self.resolution,
            "source_annotation_ids": list(self.source_annotation_ids),
        }


def _pair_key(annotation: Annotation) -> tuple[str, str, str]:
    first, second = sorted((annotation.candidate_a, annotation.candidate_b))
    return annotation.fault_id, first, second


def _recency_factor(current: datetime, earliest: datetime, latest: datetime) -> float:
    span = (latest - earliest).total_seconds()
    if span <= 0:
        return 1.0
    position = (current - earliest).total_seconds() / span
    return 0.5 + 0.5 * position


def resolve_preferences(
    raw_annotations: Iterable[dict[str, Any]],
) -> tuple[list[ResolvedPair], dict[str, Any]]:
    annotations = [Annotation.from_dict(item) for item in raw_annotations]
    groups: dict[tuple[str, str, str], list[Annotation]] = {}
    for annotation in annotations:
        if annotation.candidate_a == annotation.candidate_b:
            raise ValueError(f"标注 {annotation.annotation_id} 的两个候选不能相同")
        groups.setdefault(_pair_key(annotation), []).append(annotation)

    resolved: list[ResolvedPair] = []
    conflicts: list[dict[str, Any]] = []
    for key, group in sorted(groups.items()):
        group = sorted(group, key=lambda item: (item.timestamp, item.annotation_id))
        earliest = min(item.timestamp for item in group)
        latest = max(item.timestamp for item in group)
        support = {group[0].candidate_a: 0.0, group[0].candidate_b: 0.0}
        annotation_details: list[dict[str, Any]] = []
        preferred_candidates: set[str] = set()
        for annotation in group:
            recency = _recency_factor(annotation.timestamp, earliest, latest)
            weight = annotation.confidence * recency
            support[annotation.preferred_candidate] = (
                support.get(annotation.preferred_candidate, 0.0) + weight
            )
            preferred_candidates.add(annotation.preferred_candidate)
            annotation_details.append(
                {
                    "annotation_id": annotation.annotation_id,
                    "preferred": annotation.preferred,
                    "preferred_candidate": annotation.preferred_candidate,
                    "confidence": annotation.confidence,
                    "timestamp": annotation.timestamp.isoformat(),
                    "recency_factor": round(recency, 6),
                    "effective_weight": round(weight, 6),
                }
            )

        had_conflict = len(preferred_candidates) > 1
        candidate_a, candidate_b = sorted((group[0].candidate_a, group[0].candidate_b))
        support_a = support.get(candidate_a, 0.0)
        support_b = support.get(candidate_b, 0.0)
        resolution = "weighted_confidence_recency"
        tie_break: dict[str, Any] | None = None
        if abs(support_a - support_b) < 1e-12:
            latest_annotation = max(group, key=lambda item: (item.timestamp, item.annotation_id))
            winner = latest_annotation.preferred_candidate
            resolution = "tie_latest_annotation"
            tie_break = {
                "latest_annotation_id": latest_annotation.annotation_id,
                "latest_timestamp": latest_annotation.timestamp.isoformat(),
            }
        elif support_a > support_b:
            winner = candidate_a
        else:
            winner = candidate_b

        preferred_side = "A" if winner == candidate_a else "B"
        resolved_pair = ResolvedPair(
            pair_id=group[0].pair_id,
            fault_id=key[0],
            candidate_a=candidate_a,
            candidate_b=candidate_b,
            preferred=preferred_side,
            preferred_candidate=winner,
            rejected_candidate=candidate_b if winner == candidate_a else candidate_a,
            annotation_count=len(group),
            had_conflict=had_conflict,
            weighted_support={
                candidate_a: round(support_a, 6),
                candidate_b: round(support_b, 6),
            },
            resolution=resolution,
            source_annotation_ids=tuple(item.annotation_id for item in group),
        )
        resolved.append(resolved_pair)

        if had_conflict:
            conflicts.append(
                {
                    "pair_id": resolved_pair.pair_id,
                    "fault_id": resolved_pair.fault_id,
                    "candidate_a": candidate_a,
                    "candidate_b": candidate_b,
                    "annotation_count": len(group),
                    "annotations": annotation_details,
                    "weighted_support": resolved_pair.weighted_support,
                    "selected_preferred_candidate": winner,
                    "selected_preferred": preferred_side,
                    "resolution": resolution,
                    "tie_break": tie_break,
                }
            )

    report = {
        "raw_annotation_count": len(annotations),
        "unique_pair_count": len(resolved),
        "conflict_pair_count": len(conflicts),
        "conflicting_annotation_count": sum(item["annotation_count"] for item in conflicts),
        "resolution_method": (
            "每个候选的 effective_weight = confidence * recency_factor；"
            "recency_factor 在组内按时间从 0.5 线性增至 1.0，"
            "以较大的加权支持决定偏好；完全平票时采用时间最新的标注。"
        ),
        "conflicts": conflicts,
    }
    return resolved, report
