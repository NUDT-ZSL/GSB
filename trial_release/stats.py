from __future__ import annotations

from collections import defaultdict
from typing import Any


def _pooled(rows: list[dict[str, Any]]) -> dict[str, Any]:
    judgment_num = sum(float(row.get("weighted_numerator") or 0.0) for row in rows)
    weight_den = sum(float(row.get("weighted_denominator") or 0.0) for row in rows)
    label_num = sum(float(row.get("weighted_label_numerator") or 0.0) for row in rows)
    correct_weight = sum(float(row.get("weighted_correct_weight") or 0.0) for row in rows)
    valid_positions = sum(int(row.get("valid_position_count") or 0) for row in rows)
    padding_positions = sum(int(row.get("padding_position_count") or 0) for row in rows)
    return {
        "step_count": len(rows),
        "valid_position_count": valid_positions,
        "padding_position_count": padding_positions,
        "effective_weight": weight_den,
        "weighted_judgment": judgment_num / weight_den if weight_den > 0 else None,
        "weighted_label_truth": label_num / weight_den if weight_den > 0 else None,
        "weighted_accuracy": correct_weight / weight_den if weight_den > 0 else None,
        "weighted_decision_rate": (
            sum(float(row.get("prediction_probability") or 0.0) * float(row.get("weighted_denominator") or 0.0) for row in rows)
            / weight_den
            if weight_den > 0
            else None
        ),
    }


def aggregate_weighted_stats(step_outputs: list[dict[str, Any]]) -> dict[str, Any]:
    experiments: dict[str, list[dict[str, Any]]] = defaultdict(list)
    tags: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in step_outputs:
        experiments[str(row["experiment_id"])].append(row)
        for tag in row.get("profile_tags", []):
            tags[str(tag)].append(row)

    return {
        "schema": "spacecraft-weighted-stats/v1",
        "overall": _pooled(step_outputs),
        "experiments": {name: _pooled(rows) for name, rows in sorted(experiments.items())},
        "profile_segments": {name: _pooled(rows) for name, rows in sorted(tags.items())},
    }
