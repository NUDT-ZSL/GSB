"""Terminology-consistency and step-completeness evidence builders."""

from __future__ import annotations

from dataclasses import dataclass

from .models import Candidate, ProcessSample
from .terminology import (
    DOMAINS,
    build_lexicon,
    cross_domain_legality,
    domain_consistency_rule,
)


@dataclass
class TermEvidence:
    domain: str
    hits: list[dict]
    misuse_pairs: list[dict]
    term_coverage: float
    covered_term_ids: list[str]
    expected_term_ids: list[str]
    canonical_hits: int
    alias_hits: int
    misuse_hits: int
    cross_domain_legality: dict
    consistency_rule: dict

    def to_jsonable(self) -> dict:
        return self.__dict__.copy()


@dataclass
class StepEvidence:
    found_seq: list[int]
    missing_seq: list[int]
    order_inversions: list[dict]
    extra_steps: list[dict]
    step_completeness: float
    merge_detected: bool

    def to_jsonable(self) -> dict:
        return self.__dict__.copy()


def build_term_evidence(
    candidate: Candidate, sample: ProcessSample
) -> TermEvidence:
    lexicon = build_lexicon(sample.domain)
    surfaces = lexicon.surfaces()
    text = candidate.text
    hits: list[dict] = []
    position = 0
    while position < len(text):
        matches = [
            surface
            for surface in surfaces
            if text.startswith(surface, position)
        ]
        if not matches:
            position += 1
            continue
        surface = max(matches, key=len)
        kind, term_ref = surfaces[surface]
        hit = {
            "surface": surface,
            "kind": kind,
            "start": position,
            "end": position + len(surface),
        }
        if kind == "misuse":
            term_id, expected = lexicon.misuses[surface]
            hit.update(
                {
                    "term_id": term_id,
                    "misuse_pair": {"wrong": surface, "expected": expected},
                }
            )
        else:
            hit["term_id"] = term_ref
        hits.append(hit)
        position += len(surface)

    spec = DOMAINS[sample.domain]
    expected_term_ids = [step.term_id for step in sample.steps]
    valid_hits = [
        hit
        for hit in hits
        if hit["kind"] in ("canonical", "alias")
        and hit["term_id"] in expected_term_ids
    ]
    covered_set = {hit["term_id"] for hit in valid_hits}
    covered = sorted(covered_set)
    coverage = len(covered) / len(expected_term_ids) if expected_term_ids else 0.0

    misuse_pairs = []
    for hit in hits:
        if hit["kind"] != "misuse":
            continue
        legality = cross_domain_legality().get(hit["surface"], [])
        misuse_pairs.append(
            {
                "wrong": hit["surface"],
                "expected": hit["misuse_pair"]["expected"],
                "term_id": hit["term_id"],
                "start": hit["start"],
                "end": hit["end"],
                "evidence_text": text[hit["start"] : hit["end"]],
                "legal_in_other_domains": legality,
                "domain_judgment": (
                    f"在{spec.domain_label}域判定为误用；"
                    "其他域合法身份不跨域套用"
                ),
            }
        )

    return TermEvidence(
        domain=sample.domain,
        hits=hits,
        misuse_pairs=misuse_pairs,
        term_coverage=round(coverage, 4),
        covered_term_ids=covered,
        expected_term_ids=expected_term_ids,
        canonical_hits=sum(1 for hit in hits if hit["kind"] == "canonical"),
        alias_hits=sum(1 for hit in hits if hit["kind"] == "alias"),
        misuse_hits=len(misuse_pairs),
        cross_domain_legality=cross_domain_legality(),
        consistency_rule=domain_consistency_rule(sample.domain),
    )


def build_step_evidence(
    candidate: Candidate, sample: ProcessSample
) -> StepEvidence:
    text = candidate.text
    keyword_to_seq = {step.keyword: step.seq for step in sample.steps}
    found_positions: list[tuple[int, int]] = []
    for keyword, seq in keyword_to_seq.items():
        start = text.find(keyword)
        if start >= 0:
            found_positions.append((start, seq))
    found_positions.sort()
    found_seq = [seq for _, seq in found_positions]

    missing_seq = [
        step.seq for step in sample.steps if step.seq not in found_seq
    ]

    inversions: list[dict] = []
    for left, right in zip(found_seq, found_seq[1:]):
        if right < left:
            inversions.append(
                {
                    "text_position": "相邻两句",
                    "first_written_seq": right,
                    "second_written_seq": left,
                    "truth_expected_order": f"{right}应排在{left}之后",
                    "inversion_pair": [left, right],
                    "adjacent_in_truth": abs(left - right) == 1,
                }
            )

    extra_steps: list[dict] = []
    for domain_spec in DOMAINS.values():
        phrase = domain_spec.extra_step_phrase
        start = text.find(phrase)
        if start >= 0:
            extra_steps.append(
                {
                    "phrase": phrase,
                    "start": start,
                    "end": start + len(phrase),
                    "reason": "真值之外的多余步骤",
                }
            )

    completeness = (
        len(found_seq) / len(sample.steps) if sample.steps else 0.0
    )

    # A merged sentence holds two truth keywords between two sentence stops.
    merge_detected = False
    segments = [segment for segment in text.split("；") if segment]
    for segment in segments:
        contained = [
            seq
            for keyword, seq in keyword_to_seq.items()
            if keyword in segment
        ]
        if len(contained) >= 2:
            merge_detected = True

    return StepEvidence(
        found_seq=found_seq,
        missing_seq=missing_seq,
        order_inversions=inversions,
        extra_steps=extra_steps,
        step_completeness=round(completeness, 4),
        merge_detected=merge_detected,
    )
