from __future__ import annotations

from typing import Any

from .config import TOP_ATTRIBUTION_COUNT, WATER_CLASS
from .influence import InfluenceResult


def _round(value: float, digits: int = 8) -> float:
    return round(float(value), digits)


def build_flip_attribution(
    *,
    target_record: dict[str, Any],
    target_probabilities_v1: dict[str, float],
    target_probabilities_v2: dict[str, float],
    predicted_label_v1: str,
    predicted_label_v2: str,
    influence_v1: InfluenceResult,
    influence_v2: InfluenceResult,
    v1_records: list[dict[str, Any]],
    v2_records: list[dict[str, Any]],
    common_probability_v1_weights: float,
    common_probability_v2_weights: float,
    top_n: int = TOP_ATTRIBUTION_COUNT,
) -> dict[str, Any]:
    p_v1 = float(target_probabilities_v1[WATER_CLASS])
    p_v2 = float(target_probabilities_v2[WATER_CLASS])
    p_common_w1 = float(common_probability_v1_weights)
    p_common_w2 = float(common_probability_v2_weights)

    v1_ids = [record["page_id"] for record in v1_records]
    v2_ids = [record["page_id"] for record in v2_records]
    v1_set = set(v1_ids)
    v2_set = set(v2_ids)
    removed_ids = sorted(v1_set - v2_set)
    added_ids = sorted(v2_set - v1_set)
    common_ids = sorted(v1_set & v2_set)
    record_by_id = {record["page_id"]: record for record in v1_records + v2_records}

    removed_stage_effect = p_common_w1 - p_v1
    weight_stage_effect = p_common_w2 - p_common_w1
    added_stage_effect = p_v2 - p_common_w2
    observed_delta = p_v2 - p_v1
    decomposition_sum = removed_stage_effect + weight_stage_effect + added_stage_effect

    attribution_records: list[dict[str, Any]] = []

    removed_raw: dict[str, float] = {}
    for sample_id in removed_ids:
        influence = influence_v1.by_id[sample_id]
        raw_contribution = -float(influence["influence_delta"])
        removed_raw[sample_id] = raw_contribution
        source_record = record_by_id[sample_id]
        attribution_records.append(
            {
                "sample_id": sample_id,
                "component": "removed_in_v2",
                "component_cn": "v2移除的v1训练样本",
                "source_id": source_record["source_id"],
                "source_name": source_record["source_name"],
                "sample_label": source_record["label"],
                "influence_delta_v1": influence["influence_delta"],
                "influence_delta_v2": None,
                "loo_water_probability_v1": influence["p_water_full"],
                "loo_without_sample_water_probability_v1": influence["p_water_leave_one_out"],
                "raw_loo_contribution": _round(raw_contribution),
                "collective_stage_effect": _round(removed_stage_effect),
                "allocated_contribution": 0.0,
                "direction": "removal_lowers_water_probability"
                if raw_contribution < 0
                else "removal_raises_water_probability"
                if raw_contribution > 0
                else "neutral",
                "constructed_single_removal_flip": influence[
                    "constructed_single_removal_flip"
                ],
                "truth_role": influence["truth"].get("role", ""),
            }
        )

    added_raw: dict[str, float] = {}
    for sample_id in added_ids:
        influence = influence_v2.by_id[sample_id]
        raw_contribution = float(influence["influence_delta"])
        added_raw[sample_id] = raw_contribution
        source_record = record_by_id[sample_id]
        attribution_records.append(
            {
                "sample_id": sample_id,
                "component": "added_in_v2",
                "component_cn": "v2新增训练样本",
                "source_id": source_record["source_id"],
                "source_name": source_record["source_name"],
                "sample_label": source_record["label"],
                "influence_delta_v1": None,
                "influence_delta_v2": influence["influence_delta"],
                "loo_water_probability_v2": influence["p_water_full"],
                "loo_without_sample_water_probability_v2": influence["p_water_leave_one_out"],
                "raw_loo_contribution": _round(raw_contribution),
                "collective_stage_effect": _round(added_stage_effect),
                "allocated_contribution": 0.0,
                "direction": "addition_lowers_water_probability"
                if raw_contribution < 0
                else "addition_raises_water_probability"
                if raw_contribution > 0
                else "neutral",
                "constructed_single_removal_flip": influence[
                    "constructed_single_removal_flip"
                ],
                "truth_role": influence["truth"].get("role", ""),
            }
        )

    removed_raw_sum = sum(removed_raw.values())
    added_raw_sum = sum(added_raw.values())
    for row in attribution_records:
        sample_id = row["sample_id"]
        if row["component"] == "removed_in_v2":
            raw = removed_raw[sample_id]
            if abs(removed_raw_sum) > 1e-12:
                allocated = removed_stage_effect * raw / removed_raw_sum
            else:
                allocated = removed_stage_effect / max(1, len(removed_ids))
        else:
            raw = added_raw[sample_id]
            if abs(added_raw_sum) > 1e-12:
                allocated = added_stage_effect * raw / added_raw_sum
            else:
                allocated = added_stage_effect / max(1, len(added_ids))
        row["allocated_contribution"] = _round(allocated)
        row["abs_allocated_contribution"] = _round(abs(allocated))

    attribution_records.sort(
        key=lambda row: (-row["abs_allocated_contribution"], row["sample_id"])
    )
    for rank, row in enumerate(attribution_records, start=1):
        row["attribution_rank"] = rank
        row["is_top_contributor"] = bool(rank <= top_n)

    common_drift_records: list[dict[str, Any]] = []
    for sample_id in common_ids:
        inf1 = influence_v1.by_id[sample_id]
        inf2 = influence_v2.by_id[sample_id]
        change = float(inf2["influence_delta"]) - float(inf1["influence_delta"])
        source_record = record_by_id[sample_id]
        common_drift_records.append(
            {
                "sample_id": sample_id,
                "component": "common_retained_boundary_drift",
                "component_cn": "两版均保留样本的影响值漂移",
                "source_id": source_record["source_id"],
                "source_name": source_record["source_name"],
                "sample_label": source_record["label"],
                "influence_delta_v1": inf1["influence_delta"],
                "influence_delta_v2": inf2["influence_delta"],
                "influence_change": _round(change),
                "abs_influence_change": _round(abs(change)),
                "note": "保留样本的边际影响随增删样本和边界重训而变化，不直接加入成员增删阶段分解",
            }
        )
    common_drift_records.sort(key=lambda row: (-row["abs_influence_change"], row["sample_id"]))
    for rank, row in enumerate(common_drift_records, start=1):
        row["drift_rank"] = rank

    source_totals: dict[str, dict[str, Any]] = {}
    for row in attribution_records:
        source_id = row["source_id"]
        bucket = source_totals.setdefault(
            source_id,
            {
                "source_id": source_id,
                "source_name": row["source_name"],
                "components": set(),
                "sample_count": 0,
                "signed_allocated_sum": 0.0,
                "abs_allocated_sum": 0.0,
                "sample_ids": [],
            },
        )
        bucket["components"].add(row["component"])
        bucket["sample_count"] += 1
        bucket["signed_allocated_sum"] += float(row["allocated_contribution"])
        bucket["abs_allocated_sum"] += float(row["abs_allocated_contribution"])
        bucket["sample_ids"].append(row["sample_id"])

    top_sources = []
    for bucket in source_totals.values():
        top_sources.append(
            {
                "source_id": bucket["source_id"],
                "source_name": bucket["source_name"],
                "components": sorted(bucket["components"]),
                "sample_count": bucket["sample_count"],
                "signed_allocated_contribution": _round(bucket["signed_allocated_sum"]),
                "abs_allocated_contribution_sum": _round(bucket["abs_allocated_sum"]),
                "top_sample_ids": sorted(
                    bucket["sample_ids"],
                    key=lambda sid: -next(
                        row["abs_allocated_contribution"]
                        for row in attribution_records
                        if row["sample_id"] == sid
                    ),
                )[:5],
            }
        )
    top_sources.sort(key=lambda item: (-item["abs_allocated_contribution_sum"], item["source_id"]))
    for rank, item in enumerate(top_sources, start=1):
        item["source_rank"] = rank
        item["is_top_source"] = bool(rank <= 3)

    flipped = predicted_label_v1 != predicted_label_v2 or (
        (p_v1 >= 0.5) != (p_v2 >= 0.5)
    )
    return {
        "target_page_id": target_record["page_id"],
        "target_true_label": target_record["label"],
        "target_class": WATER_CLASS,
        "flipped": bool(flipped),
        "prediction_comparison": {
            "v1": {
                "predicted_label": predicted_label_v1,
                "water_probability": _round(p_v1),
                "all_probabilities": {k: _round(v) for k, v in target_probabilities_v1.items()},
            },
            "v2": {
                "predicted_label": predicted_label_v2,
                "water_probability": _round(p_v2),
                "all_probabilities": {k: _round(v) for k, v in target_probabilities_v2.items()},
            },
            "observed_water_probability_change_v2_minus_v1": _round(observed_delta),
        },
        "set_difference": {
            "v1_count": len(v1_ids),
            "v2_count": len(v2_ids),
            "common_count": len(common_ids),
            "removed_ids": removed_ids,
            "added_ids": added_ids,
            "common_ids": common_ids,
        },
        "exact_stage_decomposition": {
            "definition": (
                "v1 full -> common IDs retrain with v1 weights gives removal stage; "
                "common base models evaluated with v2 weights gives weight-recalibration stage; "
                "common -> v2 full gives addition stage."
            ),
            "p_common_with_v1_weights_water": _round(p_common_w1),
            "p_common_with_v2_weights_water": _round(p_common_w2),
            "removed_samples_stage_effect": _round(removed_stage_effect),
            "ensemble_weight_recalibration_effect": _round(weight_stage_effect),
            "added_samples_stage_effect": _round(added_stage_effect),
            "decomposition_sum": _round(decomposition_sum),
            "observed_delta": _round(observed_delta),
            "abs_check_error": _round(abs(decomposition_sum - observed_delta), 12),
        },
        "allocation_method": (
            "Individual LOO contributions are non-additive under retraining. Sample rows retain "
            "raw LOO contributions; allocated contributions distribute each exact collective stage "
            "effect in proportion to signed raw LOO contributions within removed/added groups."
        ),
        "attribution_records": attribution_records,
        "top_attribution_records": attribution_records[:top_n],
        "common_influence_drift_top": common_drift_records[:top_n],
        "common_influence_drift_records": common_drift_records,
        "top_sources": top_sources,
    }
