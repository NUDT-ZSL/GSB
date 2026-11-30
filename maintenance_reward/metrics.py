from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

from .conflicts import ResolvedPair
from .domain import Fault, Suggestion
from .model import RewardModel, score_texts
from .tokenizer import CharTokenizer


def pair_accuracy_from_differences(differences: Sequence[float]) -> dict[str, Any]:
    wins = sum(1 for difference in differences if difference > 0.0)
    ties = sum(1 for difference in differences if abs(difference) <= 1e-12)
    losses = len(differences) - wins - ties
    accuracy = (wins + 0.5 * ties) / len(differences) if differences else 0.0
    return {
        "pair_count": len(differences),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "pairwise_accuracy": accuracy,
    }


def ndcg_at_k(
    ranked_ids: Sequence[str],
    relevance: Mapping[str, float],
    k: int,
) -> dict[str, Any]:
    effective_k = max(1, min(k, len(ranked_ids)))

    def gain(value: float) -> float:
        return (2.0**value) - 1.0

    dcg = 0.0
    for rank, suggestion_id in enumerate(ranked_ids[:effective_k], start=1):
        dcg += gain(float(relevance.get(suggestion_id, 0.0))) / math.log2(rank + 1)

    ideal_ids = sorted(
        ranked_ids,
        key=lambda suggestion_id: (-float(relevance.get(suggestion_id, 0.0)), suggestion_id),
    )
    idcg = 0.0
    for rank, suggestion_id in enumerate(ideal_ids[:effective_k], start=1):
        idcg += gain(float(relevance.get(suggestion_id, 0.0))) / math.log2(rank + 1)

    score = dcg / idcg if idcg > 0.0 else 1.0
    return {
        "k": effective_k,
        "ndcg": score,
        "dcg": dcg,
        "idcg": idcg,
        "ranked_ids": list(ranked_ids[:effective_k]),
        "ideal_ids": ideal_ids[:effective_k],
    }


def relevance_from_pairs(pairs: Iterable[ResolvedPair]) -> dict[str, float]:
    wins: dict[str, float] = defaultdict(float)
    losses: dict[str, float] = defaultdict(float)
    for pair in pairs:
        wins[pair.preferred_candidate] += 1.0
        losses[pair.rejected_candidate] += 1.0
    all_ids = set(wins) | set(losses)
    return {
        suggestion_id: wins[suggestion_id] - losses[suggestion_id]
        for suggestion_id in sorted(all_ids)
    }


def evaluate_holdout_pairs(
    model: RewardModel,
    tokenizer: CharTokenizer,
    pairs: Sequence[ResolvedPair],
    faults: Mapping[str, Fault],
    suggestions: Mapping[str, Suggestion],
    k: int = 3,
) -> dict[str, Any]:
    fault_texts: list[str] = []
    suggestion_texts: list[str] = []
    for pair in pairs:
        fault = faults[pair.fault_id]
        chosen = suggestions[pair.preferred_candidate]
        rejected = suggestions[pair.rejected_candidate]
        fault_texts.extend([fault.fault_text, fault.fault_text])
        suggestion_texts.extend([chosen.text, rejected.text])

    scores = score_texts(model, tokenizer, fault_texts, suggestion_texts)
    differences: list[float] = []
    details: list[dict[str, Any]] = []
    for index, pair in enumerate(pairs):
        chosen_score = scores[index * 2]
        rejected_score = scores[index * 2 + 1]
        difference = chosen_score - rejected_score
        differences.append(difference)
        details.append(
            {
                "pair_id": pair.pair_id,
                "fault_id": pair.fault_id,
                "preferred_candidate": pair.preferred_candidate,
                "rejected_candidate": pair.rejected_candidate,
                "preferred_score": chosen_score,
                "rejected_score": rejected_score,
                "score_margin": difference,
                "correct": difference > 0.0,
                "tie": abs(difference) <= 1e-12,
            }
        )

    accuracy = pair_accuracy_from_differences(differences)
    accuracy.update(
        {
            "mean_margin": sum(differences) / len(differences) if differences else 0.0,
            "min_margin": min(differences) if differences else 0.0,
            "details": details,
        }
    )

    holdout_fault_ids = sorted({pair.fault_id for pair in pairs})
    candidates_by_fault: dict[str, list[Suggestion]] = defaultdict(list)
    for suggestion in suggestions.values():
        candidates_by_fault[suggestion.fault_id].append(suggestion)

    all_fault_texts: list[str] = []
    all_suggestion_texts: list[str] = []
    all_suggestion_ids: list[str] = []
    for fault_id in holdout_fault_ids:
        candidates = sorted(
            candidates_by_fault.get(fault_id, []),
            key=lambda item: (item.generation_order, item.suggestion_id),
        )
        fault = faults[fault_id]
        for candidate in candidates:
            all_fault_texts.append(fault.fault_text)
            all_suggestion_texts.append(candidate.text)
            all_suggestion_ids.append(candidate.suggestion_id)

    candidate_scores = score_texts(
        model, tokenizer, all_fault_texts, all_suggestion_texts
    )
    scores_by_id = dict(zip(all_suggestion_ids, candidate_scores, strict=True))
    ndcg_details: list[dict[str, Any]] = []
    for fault_id in holdout_fault_ids:
        candidates = sorted(
            candidates_by_fault.get(fault_id, []),
            key=lambda item: (item.generation_order, item.suggestion_id),
        )
        ranked = sorted(
            candidates,
            key=lambda item: (-scores_by_id[item.suggestion_id], item.suggestion_id),
        )
        relevance = {
            candidate.suggestion_id: candidate.reference_relevance
            for candidate in candidates
        }
        ndcg_result = ndcg_at_k(
            [candidate.suggestion_id for candidate in ranked],
            relevance,
            k,
        )
        ndcg_details.append(
            {
                "fault_id": fault_id,
                **ndcg_result,
                "relevance": relevance,
            }
        )

    mean_ndcg = (
        sum(item["ndcg"] for item in ndcg_details) / len(ndcg_details)
        if ndcg_details
        else 0.0
    )
    return {
        **accuracy,
        "ndcg": {
            "k": k,
            "mean_ndcg": mean_ndcg,
            "fault_count": len(ndcg_details),
            "details": ndcg_details,
        },
    }
