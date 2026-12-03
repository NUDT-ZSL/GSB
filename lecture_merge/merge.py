"""Constrained grouping, group scoring and revision-difference classification."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any

from .alignment import PairComparison, compare_paragraphs
from .data import LectureRecord, ParagraphRecord, VersionRecord
from .text import jaccard


@dataclass
class CandidatePair:
    pair_id: str
    comparison: PairComparison

    @property
    def left_id(self) -> str:
        return self.comparison.left.paragraph_id

    @property
    def right_id(self) -> str:
        return self.comparison.right.paragraph_id

    @property
    def key(self) -> frozenset[str]:
        return frozenset((self.left_id, self.right_id))


@dataclass
class ParagraphGroup:
    group_id: str
    lecture_id: str
    members: list[ParagraphRecord]
    score: float
    score_breakdown: dict[str, Any]
    difference_type: str
    difference_evidence: dict[str, Any]
    confidence: float
    low_confidence: bool
    conflict: bool
    reasons: list[str] = field(default_factory=list)
    conflict_pairs: list[CandidatePair] = field(default_factory=list)
    counterpart_group_ids: list[str] = field(default_factory=list)

    @property
    def member_ids(self) -> list[str]:
        return [member.paragraph_id for member in self.members]

    def version_ids(self) -> list[str]:
        return sorted({member.version_id for member in self.members})

    def by_version(self) -> dict[str, list[ParagraphRecord]]:
        result: dict[str, list[ParagraphRecord]] = {}
        for member in self.members:
            result.setdefault(member.version_id, []).append(member)
        for members in result.values():
            members.sort(key=lambda item: item.order_no)
        return result


@dataclass
class MergeResult:
    lecture: LectureRecord
    candidates: list[CandidatePair]
    groups: list[ParagraphGroup]
    exclusions: list[CandidatePair]
    anomalies: list[dict[str, Any]]


def _stable_group_id(lecture_id: str, member_ids: list[str]) -> str:
    payload = lecture_id + "\x1f" + "\x1f".join(sorted(member_ids))
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:10]
    return f"G-{digest}"


def _pair_id(left: ParagraphRecord, right: ParagraphRecord) -> str:
    first, second = sorted((left.paragraph_id, right.paragraph_id))
    payload = first + "\x1f" + second
    return "P-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def generate_candidates(lecture: LectureRecord) -> list[CandidatePair]:
    paragraphs = lecture.paragraphs()
    candidates: list[CandidatePair] = []
    for index, left in enumerate(paragraphs):
        for right in paragraphs[index + 1:]:
            if left.version_id == right.version_id:
                continue
            candidates.append(CandidatePair(
                pair_id=_pair_id(left, right),
                comparison=compare_paragraphs(left, right),
            ))
    return candidates


def _support_connectivity(
    members: list[ParagraphRecord],
    pair_lookup: dict[frozenset[str], CandidatePair],
    floor: float,
) -> tuple[bool, list[CandidatePair]]:
    if len(members) == 1:
        return True, []
    member_ids = {member.paragraph_id for member in members}
    support: list[CandidatePair] = []
    adjacency: dict[str, set[str]] = {member_id: set() for member_id in member_ids}
    for index, left in enumerate(members):
        for right in members[index + 1:]:
            if left.version_id == right.version_id:
                continue
            pair = pair_lookup.get(frozenset((left.paragraph_id, right.paragraph_id)))
            if pair is None:
                continue
            if pair.comparison.conflict:
                return False, []
            if pair.comparison.score < floor:
                continue
            support.append(pair)
            adjacency[left.paragraph_id].add(right.paragraph_id)
            adjacency[right.paragraph_id].add(left.paragraph_id)
    if not support:
        return False, []
    seen = {members[0].paragraph_id}
    frontier = [members[0].paragraph_id]
    while frontier:
        current = frontier.pop()
        for neighbour in adjacency[current]:
            if neighbour not in seen:
                seen.add(neighbour)
                frontier.append(neighbour)
    return len(seen) == len(member_ids), support


def _group_score(
    members: list[ParagraphRecord],
    support: list[CandidatePair],
) -> tuple[float, dict[str, Any], float]:
    if not support:
        return 1.0, {
            "overall": 1.0,
            "lexical": 1.0,
            "signature": 1.0,
            "step_sequence": 1.0,
            "order": 1.0,
            "formula_equivalence": 1.0,
            "support_pairs": 0,
            "singleton": True,
        }, 0.35
    overall = sum(pair.comparison.score for pair in support) / len(support)
    lexical = sum(pair.comparison.lexical_score for pair in support) / len(support)
    signature = sum(pair.comparison.signature_score for pair in support) / len(support)
    steps = sum(pair.comparison.step_score for pair in support) / len(support)
    order = sum(pair.comparison.order_score for pair in support) / len(support)
    version_signature_sets: dict[str, set[str]] = {}
    for member in members:
        version_signature_sets.setdefault(member.version_id, set()).update(
            member.signature_values
        )
    signature_sets = [
        values for values in version_signature_sets.values() if values
    ]
    if signature_sets:
        common = set.intersection(*signature_sets)
        union = set.union(*signature_sets)
        formula_equivalence = len(common) / len(union) if union else 1.0
    else:
        formula_equivalence = 1.0
    anomaly_penalty = 0.04 * sum(
        len(member.anomalies) for member in members
    )
    confidence = max(0.0, min(1.0, overall - anomaly_penalty))
    breakdown = {
        "overall": round(overall, 6),
        "lexical": round(lexical, 6),
        "signature": round(signature, 6),
        "step_sequence": round(steps, 6),
        "order": round(order, 6),
        "formula_equivalence": round(formula_equivalence, 6),
        "support_pairs": len(support),
        "singleton": False,
    }
    return round(overall, 6), breakdown, round(confidence, 6)


def _group_neighbours(lecture: LectureRecord, group: ParagraphGroup) -> tuple[bool, bool]:
    """Whether the group touches the first/last revision and has sequence neighbours."""
    versions = lecture.versions
    group_version_ids = set(group.version_ids())
    first_version = versions[0].version_id if versions else None
    last_version = versions[-1].version_id if versions else None
    is_first = first_version in group_version_ids
    is_last = last_version in group_version_ids
    all_orders = sorted(member.order_no for member in group.members)
    has_before = any(
        paragraph.order_no < all_orders[0]
        for paragraph in lecture.paragraphs()
    )
    has_after = any(
        paragraph.order_no > all_orders[-1]
        for paragraph in lecture.paragraphs()
    )
    return has_before, has_after


def _group_difference(
    lecture: LectureRecord,
    group: ParagraphGroup,
    group_of_paragraph: dict[str, str],
    pair_lookup: dict[frozenset[str], CandidatePair],
) -> None:
    by_version = group.by_version()
    versions = {version.version_id: version for version in lecture.versions}
    version_order = [version.version_id for version in lecture.versions]
    present_versions = [version for version in version_order if version in by_version]
    counts = {version: len(by_version[version]) for version in present_versions}

    conflict_pairs: list[CandidatePair] = []
    for index, left in enumerate(group.members):
        for right in group.members[index + 1:]:
            if left.version_id == right.version_id:
                continue
            if left.paragraph_id not in group_of_paragraph:
                continue
            pair = pair_lookup.get(frozenset((left.paragraph_id, right.paragraph_id)))
            if pair and pair.comparison.conflict:
                conflict_pairs.append(pair)
    for member in group.members:
        for pair in pair_lookup.values():
            if pair.key not in {
                frozenset((member.paragraph_id, other.paragraph_id))
                for other in group.members if other.paragraph_id != member.paragraph_id
            } and member.paragraph_id in pair.key and pair.comparison.conflict:
                raw_score = pair.comparison.components.get("raw_score", 0.0)
                if (
                    raw_score >= 0.50
                    and pair not in conflict_pairs
                ):
                    conflict_pairs.append(pair)
    group.conflict_pairs = conflict_pairs
    counterparts = sorted({
        group_of_paragraph[pair.left_id if pair.left_id not in group.member_ids
                           else pair.right_id]
        for pair in conflict_pairs
        if (pair.left_id not in group.member_ids or pair.right_id not in group.member_ids)
        and (
            pair.left_id in group_of_paragraph and pair.right_id in group_of_paragraph
        )
    })
    group.counterpart_group_ids = counterparts

    text_values = {
        member.normalized_text for member in group.members if member.normalized_text
    }
    normalized_sources = {
        formula.result.normalized
        for member in group.members
        for formula in member.formulas
        if formula.result.parse_status != "empty"
    }
    version_signature_sets: dict[str, set[str]] = {}
    for member in group.members:
        version_signature_sets.setdefault(member.version_id, set()).update(
            member.signature_values
        )
    signature_sets = [
        values for values in version_signature_sets.values() if values
    ]
    if signature_sets:
        common_signatures = set.intersection(*signature_sets)
        union_signatures = set.union(*signature_sets)
        formula_equivalence = (
            len(common_signatures) / len(union_signatures)
            if union_signatures else 1.0
        )
        signatures_equal = all(
            values == signature_sets[0] for values in signature_sets
        )
    else:
        formula_equivalence = 1.0
        signatures_equal = True

    support_pairs = [
        pair for pair in pair_lookup.values()
        if pair.left_id in group.member_ids and pair.right_id in group.member_ids
    ]
    reordered = any(
        pair.comparison.step_alignment.reordered for pair in support_pairs
    )
    step_counts = {
        version: sum(len(member.steps) for member in by_version[version])
        for version in present_versions
    }
    counts_differ = len(set(counts.values())) > 1
    step_counts_differ = len(set(step_counts.values())) > 1
    first_revision = lecture.versions[0].revision_no if lecture.versions else 0
    last_revision = lecture.versions[-1].revision_no if lecture.versions else 0
    present_revisions = [versions[version].revision_no for version in present_versions]

    evidence: dict[str, Any] = {
        "versions_present": present_versions,
        "version_revisions": {
            version: versions[version].revision_no for version in present_versions
        },
        "member_counts": counts,
        "step_counts": step_counts,
        "formula_equivalence": round(formula_equivalence, 6),
        "formula_signatures_equal": signatures_equal,
        "normalized_formula_variants": sorted(normalized_sources),
        "text_variants": sorted(text_values),
        "steps_reordered": reordered,
        "counts_differ_across_versions": counts_differ,
        "step_counts_differ_across_versions": step_counts_differ,
    }

    if conflict_pairs:
        group.difference_type = "conflict"
        group.reasons = [
            "mutually_exclusive_claims_not_merged",
            "numeric_or_conclusion_or_step_basis_mismatch",
        ]
        evidence["conflict_pairs"] = [
            {
                "pair_id": pair.pair_id,
                "paragraphs": [pair.left_id, pair.right_id],
                "reasons": pair.comparison.conflict_reasons,
            }
            for pair in conflict_pairs
        ]
    elif (
        present_revisions
        and min(present_revisions) == first_revision
        and max(present_revisions) < last_revision
        and len(group.members) == 1
    ):
        group.difference_type = "absent_in_later_revision"
        group.reasons = ["paragraph_has_no_descendant_in_the_latest_revisions"]
    elif (
        present_revisions
        and len(present_versions) == 1
        and max(present_revisions) > first_revision
    ):
        group.difference_type = "addition"
        group.reasons = [
            "paragraph_appears_only_in_a_later_revision",
            "no_prior_counterpart_claim",
        ]
    elif (
        (text_values and len(text_values) > 1)
        or reordered
        or len(normalized_sources) > 1
    ):
        if signatures_equal or formula_equivalence >= 0.5:
            group.difference_type = "replacement"
            group.reasons = [
                "equivalent_formula_structure_with_wording_or_order_change",
            ]
        else:
            group.difference_type = "conflict"
            group.reasons = [
                "formula_signature_sets_are_not_equivalent",
                "manual_review_required_before_merging",
            ]
    elif counts_differ or step_counts_differ:
        group.difference_type = "addition"
        group.reasons = [
            "one_version_has_more_paragraphs_or_steps",
            "inserted_steps_do_not_reinterpret_the_shared_result",
        ]
    else:
        group.difference_type = "none"
        group.reasons = ["all_versions_share_the_same_text_and_signature"]

    group.difference_evidence = evidence
    if group.difference_type == "conflict":
        group.conflict = True
        group.low_confidence = True
    if group.difference_type in ("addition", "absent_in_later_revision"):
        group.low_confidence = True


def merge_lecture(
    lecture: LectureRecord,
    *,
    merge_threshold: float = 0.50,
    support_floor: float = 0.28,
    low_confidence_threshold: float = 0.62,
) -> MergeResult:
    candidates = generate_candidates(lecture)
    pair_lookup = {pair.key: pair for pair in candidates}
    exclusions = [pair for pair in candidates if pair.comparison.conflict]

    groups: list[ParagraphGroup] = []
    for paragraph in lecture.paragraphs():
        groups.append(ParagraphGroup(
            group_id=_stable_group_id(lecture.lecture_id, [paragraph.paragraph_id]),
            lecture_id=lecture.lecture_id,
            members=[paragraph],
            score=1.0,
            score_breakdown={
                "overall": 1.0,
                "singleton": True,
                "support_pairs": 0,
            },
            difference_type="none",
            difference_evidence={},
            confidence=0.35,
            low_confidence=True,
            conflict=False,
        ))
    paragraph_group = {
        group.members[0].paragraph_id: group for group in groups
    }

    sorted_candidates = sorted(
        (pair for pair in candidates if not pair.comparison.conflict),
        key=lambda pair: pair.comparison.score,
        reverse=True,
    )
    for pair in sorted_candidates:
        left_group = paragraph_group[pair.left_id]
        right_group = paragraph_group[pair.right_id]
        if left_group.group_id == right_group.group_id:
            continue
        secondary_merge = (
            pair.comparison.score >= 0.20
            and pair.comparison.components.get("exact_signature_overlap", 0) > 0
            and (
                len(left_group.members) == 1
                or len(right_group.members) == 1
            )
        )
        if pair.comparison.score < merge_threshold and not secondary_merge:
            continue
        merged_members = sorted(
            left_group.members + right_group.members,
            key=lambda member: (member.version_id, member.order_no, member.paragraph_id),
        )
        connected, support = _support_connectivity(
            merged_members, pair_lookup, support_floor
        )
        if not connected:
            continue
        blocked = False
        for index, left in enumerate(merged_members):
            for right in merged_members[index + 1:]:
                if left.version_id == right.version_id:
                    continue
                internal = pair_lookup.get(
                    frozenset((left.paragraph_id, right.paragraph_id))
                )
                if internal and internal.comparison.conflict:
                    blocked = True
                    break
            if blocked:
                break
        if blocked:
            continue
        score, breakdown, confidence = _group_score(merged_members, support)
        member_ids = [member.paragraph_id for member in merged_members]
        merged_group = ParagraphGroup(
            group_id=_stable_group_id(lecture.lecture_id, member_ids),
            lecture_id=lecture.lecture_id,
            members=merged_members,
            score=score,
            score_breakdown=breakdown,
            difference_type="none",
            difference_evidence={},
            confidence=confidence,
            low_confidence=confidence < low_confidence_threshold,
            conflict=False,
        )
        for member in merged_members:
            paragraph_group[member.paragraph_id] = merged_group
        groups = [
            group for group in groups
            if group.group_id not in (left_group.group_id, right_group.group_id)
        ]
        groups.append(merged_group)

    groups.sort(key=lambda group: (
        min(member.order_no for member in group.members),
        min(member.version_id for member in group.members),
        group.group_id,
    ))
    group_of_paragraph = {
        member.paragraph_id: group.group_id
        for group in groups for member in group.members
    }
    for group in groups:
        _group_difference(lecture, group, group_of_paragraph, pair_lookup)
        group.confidence = round(
            max(0.0, min(1.0, group.confidence - (0.15 if group.conflict else 0.0))),
            6,
        )
        group.low_confidence = (
            group.low_confidence
            or group.confidence < low_confidence_threshold
            or len(group.members) == 1
        )

    anomalies = _collect_anomalies(lecture, groups, candidates, groups)
    return MergeResult(
        lecture=lecture,
        candidates=candidates,
        groups=groups,
        exclusions=exclusions,
        anomalies=anomalies,
    )


def _collect_anomalies(
    lecture: LectureRecord,
    groups: list[ParagraphGroup],
    candidates: list[CandidatePair],
    all_groups: list[ParagraphGroup],
) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    for paragraph in lecture.paragraphs():
        for anomaly in paragraph.anomalies:
            anomalies.append({
                **anomaly,
                "lecture_id": lecture.lecture_id,
                "paragraph_id": paragraph.paragraph_id,
                "version_id": paragraph.version_id,
                "severity": "warning" if anomaly["type"] in {
                    "unknown_symbol", "empty_formula", "parse_error",
                    "unalignable_step", "empty_paragraph",
                } else "info",
            })
    for pair in candidates:
        if pair.comparison.score < 0.30 and pair.comparison.components.get(
            "raw_score", 0.0
        ) < 0.50:
            continue
        for anomaly in pair.comparison.step_alignment.anomalies:
            anomalies.append({
                **anomaly,
                "lecture_id": lecture.lecture_id,
                "pair_id": pair.pair_id,
                "severity": "info",
            })
    group_map = {
        member.paragraph_id: group.group_id
        for group in groups for member in group.members
    }
    for paragraph in lecture.paragraphs():
        if paragraph.paragraph_id not in group_map:
            anomalies.append({
                "type": "unassigned_paragraph",
                "lecture_id": lecture.lecture_id,
                "paragraph_id": paragraph.paragraph_id,
                "severity": "error",
            })
    return anomalies
