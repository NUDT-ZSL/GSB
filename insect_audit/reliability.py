"""Annotator reliability and targeted training recommendations."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import AnalysisConfig
from .models import Dataset, PairMatch


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def build_annotator_summary(
    dataset: Dataset,
    photo_results: list[dict[str, Any]],
    clusters: list[dict[str, Any]],
    config: AnalysisConfig,
) -> list[dict[str, Any]]:
    """Summarize baseline adoption, consistency, and isolated-box contribution."""

    annotators = sorted(
        set(dataset.declared_annotators)
        | set(dataset.history)
        | {box.annotator_id for box in dataset.boxes}
    )
    stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "boxes": 0,
            "evaluated_boxes": 0,
            "matched_boxes": 0,
            "isolated_boxes": 0,
            "baseline_selected_photos": 0,
            "baseline_boxes_adopted": 0,
            "single_annotator_photos": 0,
        }
    )
    for result in photo_results:
        photo_id = result["photo_id"]
        annotator_ids = result["annotator_ids"]
        pair_results: list[PairMatch] = result["_pair_results"]
        groups = result["_groups"]
        baseline = result["baseline_annotator"]
        if baseline is not None:
            stats[baseline]["baseline_selected_photos"] += 1
        if len(annotator_ids) == 1:
            stats[annotator_ids[0]]["single_annotator_photos"] += 1
        for annotator_id in annotator_ids:
            stats[annotator_id]["boxes"] += len(groups.get(annotator_id, []))
        if not pair_results:
            continue
        matched_ids_by_annotator: dict[str, set[str]] = defaultdict(set)
        for pair in pair_results:
            for match in pair.matches:
                matched_ids_by_annotator[match.baseline_annotator].add(
                    match.baseline_box.box_id
                )
                matched_ids_by_annotator[match.peer_annotator].add(match.peer_box.box_id)
        baseline_matched = len(matched_ids_by_annotator.get(baseline or "", set()))
        stats[baseline]["baseline_boxes_adopted"] += baseline_matched
        for annotator_id in annotator_ids:
            boxes = groups.get(annotator_id, [])
            matched_ids = matched_ids_by_annotator.get(annotator_id, set())
            stats[annotator_id]["evaluated_boxes"] += len(boxes)
            stats[annotator_id]["matched_boxes"] += len(matched_ids)
            stats[annotator_id]["isolated_boxes"] += sum(
                1 for box in boxes if box.box_id not in matched_ids
            )

    cluster_annotators: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cluster in clusters:
        if cluster["attribution"] != "systematic_caliber_disagreement":
            continue
        for annotator_id in cluster["annotators"]:
            cluster_annotators[annotator_id].append(cluster)

    def combined_rate_for(annotator_id: str) -> float | None:
        current = stats[annotator_id]
        history = dataset.history.get(annotator_id)
        reviewed = (history.reviewed_boxes if history else 0) + current["evaluated_boxes"]
        matched = (history.matched_boxes if history else 0) + current["matched_boxes"]
        return _rate(matched, reviewed)

    rates = {annotator_id: combined_rate_for(annotator_id) for annotator_id in annotators}

    rows: list[dict[str, Any]] = []
    for annotator_id in annotators:
        current = stats[annotator_id]
        history = dataset.history.get(annotator_id)
        historical_reviewed = history.reviewed_boxes if history else 0
        historical_matched = history.matched_boxes if history else 0
        historical_isolated = history.isolated_boxes if history else 0
        historical_baseline = history.accepted_as_baseline if history else 0
        combined_reviewed = historical_reviewed + current["evaluated_boxes"]
        combined_matched = historical_matched + current["matched_boxes"]
        combined_isolated = historical_isolated + current["isolated_boxes"]
        current_rate = _rate(current["matched_boxes"], current["evaluated_boxes"])
        historical_rate = _rate(historical_matched, historical_reviewed)
        combined_rate = rates[annotator_id]
        isolated_ratio = _rate(combined_isolated, max(1, combined_reviewed))
        insufficient = combined_reviewed < config.training_min_samples
        systematic = cluster_annotators.get(annotator_id, [])
        systematic_likely_attributable = False
        for cluster in systematic:
            member_rates = [
                rates[member_id]
                for member_id in cluster["annotators"]
                if rates.get(member_id) is not None
            ]
            if len(cluster["annotators"]) == 1:
                systematic_likely_attributable = True
            elif combined_rate is not None and member_rates:
                systematic_likely_attributable = (
                    combined_rate + 0.10 < max(member_rates)
                )

        if insufficient:
            training = "数据量过少，暂不足以给出培训结论"
            needs_training = False
        elif combined_rate is not None and combined_rate < config.training_consistency_threshold:
            if systematic:
                training = "建议培训：同类昆虫的类群口径系统性分歧，需统一分类边界"
            else:
                training = "建议培训：框定位与漏标/误标一致性偏低"
            needs_training = True
        elif isolated_ratio is not None and isolated_ratio > config.training_isolated_ratio_threshold:
            training = "建议培训：孤立未匹配框比例偏高，重点检查随机点错位置"
            needs_training = True
        elif systematic and systematic_likely_attributable:
            training = "建议培训：跨照片重复的类群口径分歧与其较低一致率相符，需统一分类边界"
            needs_training = True
        elif systematic:
            training = "建议专家复核：存在跨照片口径分歧簇；仅凭当前数据不据此单独判定其需要培训"
            needs_training = False
        else:
            training = "暂无培训提示"
            needs_training = False

        rows.append(
            {
                "annotator_id": annotator_id,
                "historical_reviewed_boxes": historical_reviewed,
                "historical_matched_boxes": historical_matched,
                "historical_isolated_boxes": historical_isolated,
                "historical_baseline_acceptances": historical_baseline,
                "current_boxes": current["boxes"],
                "current_evaluated_boxes": current["evaluated_boxes"],
                "current_matched_boxes": current["matched_boxes"],
                "current_isolated_boxes": current["isolated_boxes"],
                "current_baseline_selected_photos": current["baseline_selected_photos"],
                "current_baseline_boxes_adopted": current["baseline_boxes_adopted"],
                "single_annotator_photos": current["single_annotator_photos"],
                "baseline_adoption_total": (
                    historical_baseline + current["baseline_selected_photos"]
                ),
                "historical_consistency_rate": (
                    round(historical_rate, 9) if historical_rate is not None else None
                ),
                "current_consistency_rate": (
                    round(current_rate, 9) if current_rate is not None else None
                ),
                "combined_consistency_rate": (
                    round(combined_rate, 9) if combined_rate is not None else None
                ),
                "combined_isolated_ratio": (
                    round(isolated_ratio, 9) if isolated_ratio is not None else None
                ),
                "isolated_box_contribution": combined_isolated,
                "systematic_cluster_ids": sorted(
                    cluster["cluster_id"] for cluster in systematic
                ),
                "insufficient_data": insufficient,
                "training_hint": training,
                "needs_training": needs_training,
            }
        )
    return rows
