"""Model-selection utilities over deterministic validation metrics."""

from __future__ import annotations

from typing import Any


def compare_configurations(all_histories: list[dict[str, Any]]) -> dict[str, Any]:
    """Select Top-1 first, then Top-5/MRR, validation loss and smaller models."""

    candidates: list[dict[str, Any]] = []
    for item in all_histories:
        final = item["history"][-1]
        validation = final["validation"]
        candidates.append(
            {
                "configuration_id": item["configuration_id"],
                "dimensions": item["dimension"],
                "temperature": item["temperature"],
                "final_loss": final["loss"],
                "positive_mean_similarity": final["positive_mean_similarity"],
                "validation_top1": validation["top1"],
                "validation_top5": validation["top5"],
                "validation_mrr": validation["mrr"],
                "selection_key": [
                    validation["top1"],
                    validation["top5"],
                    validation["mrr"],
                    -final["loss"],
                    -item["dimension"],
                    -item["temperature"],
                ],
            }
        )
    if not candidates:
        raise ValueError("no training configurations were supplied")
    best = max(candidates, key=lambda row: tuple(row["selection_key"]))
    return {
        **best,
        "selection_policy": (
            "maximize validation Top-1, then Top-5, then MRR; break ties with "
            "lower validation loss, smaller dimension and lower temperature"
        ),
        "candidate_summaries": candidates,
    }

