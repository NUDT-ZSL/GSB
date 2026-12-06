"""Accept/reject adjudication and deterministic composite scoring."""

from __future__ import annotations

import torch

from .evidence import StepEvidence, TermEvidence, build_step_evidence, build_term_evidence
from .models import Candidate, ProcessSample

# Fixed weights make composite scores reproducible across reruns.
WEIGHTS = {
    "term_coverage": 0.35,
    "step_completeness": 0.40,
    "misuse_penalty": 0.15,
    "order_penalty": 0.10,
}


def _reject_reasons(
    sample: ProcessSample,
    term_evidence: TermEvidence,
    step_evidence: StepEvidence,
    misuse_threshold: int,
) -> list[dict]:
    reasons: list[dict] = []
    if term_evidence.misuse_hits > misuse_threshold:
        reasons.append(
            {
                "reason_code": "R_TERM_MISUSE",
                "reason": (
                    f"术语误用{term_evidence.misuse_hits}处，"
                    f"超出允许阈值{misuse_threshold}"
                ),
                "evidence": [
                    {
                        "start": pair["start"],
                        "end": pair["end"],
                        "quote": pair["evidence_text"],
                        "misuse_pair": {
                            "wrong": pair["wrong"],
                            "expected": pair["expected"],
                        },
                        "domain_judgment": pair["domain_judgment"],
                    }
                    for pair in term_evidence.misuse_pairs
                ],
            }
        )
    if step_evidence.missing_seq:
        reasons.append(
            {
                "reason_code": "R_STEP_MISSING",
                "reason": (
                    "缺失真值步骤序号："
                    + ",".join(str(seq) for seq in step_evidence.missing_seq)
                ),
                "evidence": [
                    {
                        "step_seq": seq,
                        "keyword": next(
                            step.keyword
                            for step in sample.steps
                            if step.seq == seq
                        ),
                    }
                    for seq in step_evidence.missing_seq
                ],
            }
        )
    if step_evidence.order_inversions:
        reasons.append(
            {
                "reason_code": "R_STEP_ORDER",
                "reason": "相邻步骤顺序错位",
                "evidence": step_evidence.order_inversions,
            }
        )
    if step_evidence.extra_steps:
        reasons.append(
            {
                "reason_code": "R_STEP_EXTRA",
                "reason": "出现真值之外的多余步骤",
                "evidence": step_evidence.extra_steps,
            }
        )
    return reasons


def composite_score(
    term_evidence: TermEvidence, step_evidence: StepEvidence
) -> dict:
    """Compute the score with torch; the same seed yields identical tensors."""
    vector = torch.tensor(
        [
            term_evidence.term_coverage,
            step_evidence.step_completeness,
            term_evidence.misuse_hits,
            len(step_evidence.order_inversions),
        ],
        dtype=torch.float64,
    )
    score = (
        WEIGHTS["term_coverage"] * vector[0]
        + WEIGHTS["step_completeness"] * vector[1]
        - WEIGHTS["misuse_penalty"] * vector[2]
        - WEIGHTS["order_penalty"] * vector[3]
    )
    value = round(float(score.item()), 4)
    return {
        "value": value,
        "score_vector": [round(float(item), 4) for item in vector.tolist()],
        "vector_order": [
            "term_coverage",
            "step_completeness",
            "misuse_count",
            "order_inversion_count",
        ],
        "weights": WEIGHTS,
    }


def divergence(
    term_evidence: TermEvidence, step_evidence: StepEvidence
) -> dict:
    """Disagreement between the two evidence families."""
    gap = abs(
        term_evidence.term_coverage - step_evidence.step_completeness
    )
    conflict = (
        term_evidence.misuse_hits > 0
        and not step_evidence.missing_seq
        and not step_evidence.order_inversions
    ) or (
        (step_evidence.missing_seq or step_evidence.order_inversions)
        and term_evidence.misuse_hits == 0
    )
    return {
        "coverage_gap": round(gap, 4),
        "cross_evidence_conflict": conflict,
        "note": (
            "术语证据与步骤证据结论互相矛盾"
            if conflict
            else "两类证据结论一致或仅存在覆盖差"
        ),
    }


def judge_candidate(
    candidate: Candidate,
    sample: ProcessSample,
    misuse_threshold: int = 0,
) -> dict:
    term_evidence = build_term_evidence(candidate, sample)
    step_evidence = build_step_evidence(candidate, sample)
    reasons = _reject_reasons(
        sample, term_evidence, step_evidence, misuse_threshold
    )
    score = composite_score(term_evidence, step_evidence)
    evidence_divergence = divergence(term_evidence, step_evidence)
    decision = "ACCEPT" if not reasons else "REJECT"
    return {
        "candidate_id": candidate.candidate_id,
        "adapter_id": candidate.adapter_id,
        "process_id": candidate.process_id,
        "domain": sample.domain,
        "domain_label": sample.domain_label,
        "decision": decision,
        "misuse_threshold": misuse_threshold,
        "reject_reasons": reasons,
        "score": score,
        "divergence": evidence_divergence,
        "term_evidence": term_evidence.to_jsonable(),
        "step_evidence": step_evidence.to_jsonable(),
        "consistency_rule": term_evidence.consistency_rule,
        "candidate_text": candidate.text,
        "mutations": candidate.mutations,
    }
