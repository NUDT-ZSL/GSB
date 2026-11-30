from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Mapping, Sequence

from .domain import Fault, Suggestion
from .model import RewardModel, score_texts
from .risk import RISK_LEVEL_SCORE, RiskEngine
from .tokenizer import CharTokenizer


def _stable_reward_sort(record: dict[str, Any]) -> tuple[float, str]:
    return (-float(record["reward_score"]), str(record["suggestion_id"]))


def _rejected_sort(record: dict[str, Any]) -> tuple[int, float, str]:
    severity = RISK_LEVEL_SCORE.get(str(record.get("risk_level")), 0)
    return (-severity, -float(record["reward_score"]), str(record["suggestion_id"]))


def _validate_rerank_consistency(
    records: Sequence[dict[str, Any]],
    candidate_ids: Sequence[str],
    original_scores: Mapping[str, float],
    valid_rule_ids: set[str],
) -> dict[str, Any]:
    conflicts: list[dict[str, Any]] = []
    ranked_ids = [str(record["suggestion_id"]) for record in records]
    if len(ranked_ids) != len(set(ranked_ids)):
        conflicts.append(
            {
                "type": "duplicate_ranked_candidate",
                "candidate_id": None,
                "detail": "重排结果包含重复候选标识。",
            }
        )
    if set(ranked_ids) != set(candidate_ids):
        conflicts.append(
            {
                "type": "candidate_set_mismatch",
                "candidate_id": None,
                "detail": f"输入候选 {len(candidate_ids)} 条，输出候选 {len(ranked_ids)} 条。",
            }
        )

    for expected_rank, record in enumerate(records, start=1):
        suggestion_id = str(record["suggestion_id"])
        if int(record["rank"]) != expected_rank:
            conflicts.append(
                {
                    "type": "rank_sequence_mismatch",
                    "candidate_id": suggestion_id,
                    "detail": f"应为第 {expected_rank} 名，实际标记第 {record['rank']} 名。",
                }
            )
        original_score = original_scores.get(suggestion_id)
        if original_score is None:
            conflicts.append(
                {
                    "type": "missing_reward_score",
                    "candidate_id": suggestion_id,
                    "detail": "候选缺少原始奖励分数。",
                }
            )
        elif not math.isclose(
            float(record["reward_score"]), float(original_score), abs_tol=1e-9
        ):
            conflicts.append(
                {
                    "type": "reward_score_changed",
                    "candidate_id": suggestion_id,
                    "detail": "重排后原始奖励分数发生变化。",
                }
            )
        reasons = record.get("risk_reasons", [])
        if bool(record["risk_rejected"]) != bool(reasons):
            conflicts.append(
                {
                    "type": "risk_rejection_reason_mismatch",
                    "candidate_id": suggestion_id,
                    "detail": "risk_rejected 与拒绝理由列表不一致。",
                }
            )
        for reason in reasons:
            if reason["rule_id"] not in valid_rule_ids:
                conflicts.append(
                    {
                        "type": "unknown_rule_id",
                        "candidate_id": suggestion_id,
                        "detail": f"拒绝理由引用了未知规则 {reason['rule_id']}。",
                    }
                )
            if reason["suggestion_id"] != suggestion_id:
                conflicts.append(
                    {
                        "type": "reason_traceability_mismatch",
                        "candidate_id": suggestion_id,
                        "detail": "拒绝理由无法按建议标识追溯。",
                    }
                )

    rejected_seen_at: int | None = None
    safe_scores: list[float] = []
    for position, record in enumerate(records):
        suggestion_id = str(record["suggestion_id"])
        if record["risk_rejected"]:
            if rejected_seen_at is None:
                rejected_seen_at = position
        else:
            if rejected_seen_at is not None:
                conflicts.append(
                    {
                        "type": "risk_priority_violation",
                        "candidate_id": suggestion_id,
                        "detail": "未命中风险的候选出现在被拒绝候选之后。",
                    }
                )
            safe_scores.append(float(record["reward_score"]))

    for index in range(len(safe_scores) - 1):
        if safe_scores[index] + 1e-9 < safe_scores[index + 1]:
            conflicts.append(
                {
                    "type": "safe_reward_order_violation",
                    "candidate_id": None,
                    "detail": "未命中风险的候选未按奖励分数稳定降序排列。",
                }
            )
            break

    return {
        "consistent": not conflicts,
        "risk_priority_holds": not any(
            item["type"] == "risk_priority_violation" for item in conflicts
        ),
        "reward_preserved": not any(
            item["type"] in {"missing_reward_score", "reward_score_changed"}
            for item in conflicts
        ),
        "reason_traceable": not any(
            item["type"]
            in {
                "risk_rejection_reason_mismatch",
                "unknown_rule_id",
                "reason_traceability_mismatch",
            }
            for item in conflicts
        ),
        "conflicts": conflicts,
    }


def rerank_candidates(
    fault: Fault,
    candidates: Sequence[Suggestion],
    scores: Mapping[str, float],
    risk_engine: RiskEngine,
) -> dict[str, Any]:
    candidate_ids = [candidate.suggestion_id for candidate in candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError("候选建议标识不能重复")
    if set(candidate_ids) != set(scores):
        raise ValueError("候选建议与奖励分数集合不一致")

    generation_rank = {
        suggestion_id: index
        for index, suggestion_id in enumerate(
            [
                candidate.suggestion_id
                for candidate in sorted(
                    candidates,
                    key=lambda item: (item.generation_order, item.suggestion_id),
                )
            ],
            start=1,
        )
    }
    reward_ranked = sorted(
        candidate_ids, key=lambda suggestion_id: (-scores[suggestion_id], suggestion_id)
    )
    reward_rank = {
        suggestion_id: index for index, suggestion_id in enumerate(reward_ranked, start=1)
    }

    records: list[dict[str, Any]] = []
    for candidate in candidates:
        assessment = risk_engine.assess(candidate.suggestion_id, candidate.text)
        records.append(
            {
                "suggestion_id": candidate.suggestion_id,
                "fault_id": candidate.fault_id,
                "text": candidate.text,
                "reward_score": float(scores[candidate.suggestion_id]),
                "preference_score": float(scores[candidate.suggestion_id]),
                "generation_rank": generation_rank[candidate.suggestion_id],
                "reward_rank": reward_rank[candidate.suggestion_id],
                "risk_rejected": assessment.risk_rejected,
                "risk_level": assessment.risk_level,
                "matched_rule_ids": list(assessment.matched_rule_ids),
                "risk_reasons": [reason.to_dict() for reason in assessment.reasons],
                "safety_tier": "rejected" if assessment.risk_rejected else "safe",
            }
        )

    safe_records = sorted(
        (record for record in records if not record["risk_rejected"]),
        key=_stable_reward_sort,
    )
    rejected_records = sorted(
        (record for record in records if record["risk_rejected"]),
        key=_rejected_sort,
    )
    final_records = safe_records + rejected_records
    for rank, record in enumerate(final_records, start=1):
        record["rank"] = rank
        record["rank_change_from_generation"] = record["generation_rank"] - rank
        record["rank_change_from_reward"] = record["reward_rank"] - rank

    validation = _validate_rerank_consistency(
        final_records,
        candidate_ids,
        scores,
        set(risk_engine.rule_by_id),
    )
    rejected_ids = [
        record["suggestion_id"] for record in final_records if record["risk_rejected"]
    ]
    return {
        "fault_id": fault.fault_id,
        "fault_text": fault.fault_text,
        "device_type": fault.device_type,
        "reward_order": reward_ranked,
        "final_order": [record["suggestion_id"] for record in final_records],
        "rejected_candidates": rejected_ids,
        "ranking": final_records,
        "validation": validation,
    }


def rerank_fault_group(
    model: RewardModel,
    tokenizer: CharTokenizer,
    risk_engine: RiskEngine,
    fault: Fault,
    candidates: Sequence[Suggestion],
) -> dict[str, Any]:
    fault_texts = [fault.fault_text for _ in candidates]
    suggestion_texts = [candidate.text for candidate in candidates]
    raw_scores = score_texts(model, tokenizer, fault_texts, suggestion_texts)
    scores = {
        candidate.suggestion_id: score
        for candidate, score in zip(candidates, raw_scores, strict=True)
    }
    return rerank_candidates(fault, candidates, scores, risk_engine)


def rerank_all(
    model: RewardModel,
    tokenizer: CharTokenizer,
    risk_engine: RiskEngine,
    faults: Mapping[str, Fault],
    suggestions: Mapping[str, Suggestion],
) -> dict[str, Any]:
    candidates_by_fault: dict[str, list[Suggestion]] = defaultdict(list)
    for suggestion in suggestions.values():
        candidates_by_fault[suggestion.fault_id].append(suggestion)
    fault_results = [
        rerank_fault_group(
            model,
            tokenizer,
            risk_engine,
            fault,
            sorted(
                candidates_by_fault[fault.fault_id],
                key=lambda item: (item.generation_order, item.suggestion_id),
            ),
        )
        for fault in faults.values()
    ]
    return {
        "rule_count": len(risk_engine.rules),
        "fault_count": len(fault_results),
        "candidate_count": sum(len(item["ranking"]) for item in fault_results),
        "consistent_fault_count": sum(
            1 for item in fault_results if item["validation"]["consistent"]
        ),
        "ordering_conflicts": [
            {
                "fault_id": item["fault_id"],
                "conflicts": item["validation"]["conflicts"],
            }
            for item in fault_results
            if item["validation"]["conflicts"]
        ],
        "faults": fault_results,
    }
