"""Revision lineage construction for paragraph groups."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .data import LectureRecord, ParagraphRecord
from .merge import MergeResult, ParagraphGroup


@dataclass
class LineageSnapshot:
    group_id: str
    lecture_id: str
    version_id: str
    revision_no: int
    present: bool
    paragraph_ids: list[str]
    orders: list[int]
    difference_type: str
    next_difference_type: str = "none"
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class LineageEdge:
    group_id: str
    lecture_id: str
    from_version: str
    to_version: str
    from_paragraph_ids: list[str]
    to_paragraph_ids: list[str]
    transition_type: str
    evidence: dict[str, Any]


@dataclass
class LineageResult:
    snapshots: list[LineageSnapshot]
    edges: list[LineageEdge]


def _content_fingerprint(members: list[ParagraphRecord]) -> dict[str, Any]:
    texts = sorted({member.normalized_text for member in members})
    signatures = sorted({
        formula.result.signature for member in members for formula in member.formulas
        if formula.result.parse_status != "empty"
    })
    normalized = sorted({
        formula.result.normalized for member in members for formula in member.formulas
        if formula.result.parse_status != "empty"
    })
    return {
        "paragraph_count": len(members),
        "step_count": sum(len(member.steps) for member in members),
        "texts": texts,
        "signatures": signatures,
        "normalized_formulas": normalized,
    }


def build_lineage(
    lecture: LectureRecord,
    result: MergeResult,
) -> LineageResult:
    snapshots: list[LineageSnapshot] = []
    edges: list[LineageEdge] = []
    versions = lecture.versions
    group_by_id = {group.group_id: group for group in result.groups}
    group_of_paragraph = {
        member.paragraph_id: group.group_id
        for group in result.groups for member in group.members
    }

    for group in result.groups:
        by_version = group.by_version()
        group_snapshots: list[LineageSnapshot] = []
        for version in versions:
            members = by_version.get(version.version_id, [])
            snapshot = LineageSnapshot(
                group_id=group.group_id,
                lecture_id=lecture.lecture_id,
                version_id=version.version_id,
                revision_no=version.revision_no,
                present=bool(members),
                paragraph_ids=[member.paragraph_id for member in members],
                orders=[member.order_no for member in members],
                difference_type="none" if members else "absent",
                evidence=_content_fingerprint(members) if members else {},
            )
            group_snapshots.append(snapshot)
            snapshots.append(snapshot)

        for index in range(len(group_snapshots) - 1):
            current = group_snapshots[index]
            following = group_snapshots[index + 1]
            transition = "none"
            evidence: dict[str, Any] = {}
            if not current.present and not following.present:
                transition = "none"
            elif not current.present and following.present:
                counterpart_present = any(
                    group_id in group_by_id
                    and current.version_id in group_by_id[group_id].by_version()
                    for group_id in group.counterpart_group_ids
                )
                transition = "conflict" if counterpart_present else "addition"
                evidence = {
                    "reason": (
                        "conflicting_counterpart_exists_in_previous_revision"
                        if counterpart_present
                        else "group_absent_in_previous_revision"
                    ),
                    "inserted_paragraphs": following.paragraph_ids,
                    "counterpart_groups": group.counterpart_group_ids,
                }
            elif current.present and not following.present:
                counterpart_present = any(
                    group_id in group_by_id
                    and following.version_id in group_by_id[group_id].by_version()
                    for group_id in group.counterpart_group_ids
                )
                transition = "conflict" if counterpart_present else "removed"
                evidence = {
                    "reason": (
                        "conflicting_counterpart_replaces_this_group"
                        if counterpart_present
                        else "no_counterpart_in_next_revision"
                    ),
                    "counterpart_groups": [
                        {
                            "group_id": group_id,
                            "versions": group_by_id[group_id].version_ids(),
                        }
                        for group_id in group.counterpart_group_ids
                        if group_id in group_by_id
                    ],
                }
            else:
                current_content = current.evidence
                following_content = following.evidence
                if group.difference_type == "conflict":
                    transition = "conflict"
                    evidence = {
                        "reason": "group_contains_disputed_numeric_or_conclusion_claim",
                        "group_difference": group.difference_evidence,
                    }
                elif (
                    current_content.get("signatures") == following_content.get("signatures")
                    and current_content.get("texts") == following_content.get("texts")
                    and current_content.get("step_count") == following_content.get("step_count")
                ):
                    transition = "none"
                    evidence = {"reason": "identical_text_and_signature_fingerprint"}
                elif (
                    following_content.get("paragraph_count", 0)
                    > current_content.get("paragraph_count", 0)
                    or following_content.get("step_count", 0)
                    > current_content.get("step_count", 0)
                ):
                    transition = "addition"
                    evidence = {
                        "reason": "new_paragraph_or_step_inserted",
                        "before": current_content,
                        "after": following_content,
                    }
                elif (
                    current_content.get("signatures") == following_content.get("signatures")
                    or current_content.get("normalized_formulas") != following_content.get("normalized_formulas")
                    or current_content.get("texts") != following_content.get("texts")
                ):
                    transition = "replacement"
                    evidence = {
                        "reason": "equivalent_structure_wording_or_order_changed",
                        "signatures_equal": (
                            current_content.get("signatures")
                            == following_content.get("signatures")
                        ),
                        "before": current_content,
                        "after": following_content,
                    }
                else:
                    transition = "conflict"
                    evidence = {
                        "reason": "formula_structure_changed_without_equivalence",
                        "before": current_content,
                        "after": following_content,
                    }
            current.next_difference_type = transition
            if current.present or following.present:
                edges.append(LineageEdge(
                    group_id=group.group_id,
                    lecture_id=lecture.lecture_id,
                    from_version=current.version_id,
                    to_version=following.version_id,
                    from_paragraph_ids=current.paragraph_ids,
                    to_paragraph_ids=following.paragraph_ids,
                    transition_type=transition,
                    evidence=evidence,
                ))

    return LineageResult(snapshots=snapshots, edges=edges)
