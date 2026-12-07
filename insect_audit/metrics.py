"""Consistency, IoU, and category-confusion metric tables."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

import numpy as np

from .models import Dataset, PairMatch, Photo


IOU_QUANTILES = (10, 25, 50, 75, 90)


def _round(value: float | None, digits: int = 9) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def iou_quantiles(values: list[float]) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    if not values:
        for percentile in IOU_QUANTILES:
            result[f"iou_p{percentile}"] = None
        return result
    array = np.asarray(values, dtype=float)
    for percentile in IOU_QUANTILES:
        result[f"iou_p{percentile}"] = _round(float(np.percentile(array, percentile)))
    return result


def _pair_class_counts(pair: PairMatch) -> tuple[Counter[str], Counter[str]]:
    baseline_counts: Counter[str] = Counter()
    peer_counts: Counter[str] = Counter()
    for match in pair.matches:
        baseline_counts[match.baseline_box.label] += 1
    for box in pair.baseline_unmatched:
        baseline_counts[box.label] += 1
    for match in pair.matches:
        peer_counts[match.peer_box.label] += 1
    for box in pair.peer_unmatched:
        peer_counts[box.label] += 1
    return baseline_counts, peer_counts


def build_consistency_metrics(
    dataset: Dataset,
    photo: Photo,
    baseline_annotator: str | None,
    pair_results: list[PairMatch],
    denominator_mode: str,
) -> dict[str, Any]:
    """Build photo/class-level consistency and confusion tables.

    Pair numerator is the number of one-to-one matched box pairs. In
    ``baseline`` mode the denominator is the sum of baseline box counts over
    compared annotator pairs. In ``union`` mode it is
    ``baseline_count + peer_count - matched_count`` per pair. The same explicit
    formula is repeated for photo-level, class-level, and batch-level rows.
    """

    if denominator_mode not in {"baseline", "union"}:
        raise ValueError("denominator_mode must be baseline or union")

    matched_pairs = sum(len(pair.matches) for pair in pair_results)
    baseline_boxes = sum(len(pair.baseline_unmatched) + len(pair.matches) for pair in pair_results)
    peer_boxes = sum(len(pair.peer_unmatched) + len(pair.matches) for pair in pair_results)
    if denominator_mode == "baseline":
        denominator = baseline_boxes
    else:
        denominator = sum(
            len(pair.matches) * 2
            + len(pair.baseline_unmatched)
            + len(pair.peer_unmatched)
            - len(pair.matches)
            for pair in pair_results
        )
    confusion_pairs = [
        confusion
        for pair in pair_results
        for confusion in pair.confusion_candidates
    ]
    confusion_pairs.sort(
        key=lambda item: (
            item["baseline_annotator"],
            item["peer_annotator"],
            item["baseline_box_id"],
            item["peer_box_id"],
        )
    )
    ious = [match.iou for pair in pair_results for match in pair.matches]
    photo_row: dict[str, Any] = {
        "scope": "photo",
        "scope_key": photo.photo_id,
        "photo_id": photo.photo_id,
        "baseline_annotator": baseline_annotator,
        "peer_annotator_count": len(pair_results),
        "denominator_mode": denominator_mode,
        "numerator_matched_pairs": matched_pairs,
        "denominator_boxes": denominator,
        "baseline_boxes": baseline_boxes,
        "peer_boxes": peer_boxes,
        "consistency_rate": _round(_rate(matched_pairs, denominator)),
        "category_confusion_pair_count": len(confusion_pairs),
        **iou_quantiles(ious),
    }

    class_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"matches": 0, "baseline": 0, "union": 0}
    )
    photo_class_rows: list[dict[str, Any]] = []
    for pair in pair_results:
        baseline_counts, peer_counts = _pair_class_counts(pair)
        match_counts = Counter(match.label for match in pair.matches)
        classes = sorted(set(baseline_counts) | set(peer_counts))
        for label in classes:
            base_count = baseline_counts[label]
            peer_count = peer_counts[label]
            match_count = match_counts[label]
            if denominator_mode == "baseline":
                class_denominator = base_count
            else:
                class_denominator = base_count + peer_count - match_count
            class_counts[label]["matches"] += match_count
            class_counts[label]["baseline"] += base_count
            class_counts[label]["union"] += base_count + peer_count - match_count
            if class_denominator > 0:
                photo_class_rows.append(
                    {
                        "scope": "photo_class",
                        "scope_key": f"{photo.photo_id}|{label}",
                        "photo_id": photo.photo_id,
                        "class_label": label,
                        "baseline_annotator": pair.baseline_annotator,
                        "peer_annotator": pair.peer_annotator,
                        "denominator_mode": denominator_mode,
                        "numerator_matched_pairs": match_count,
                        "denominator_boxes": class_denominator,
                        "consistency_rate": _round(_rate(match_count, class_denominator)),
                    }
                )

    class_summary: list[dict[str, Any]] = []
    for label in dataset.classes:
        counts = class_counts.get(label, {"matches": 0, "baseline": 0, "union": 0})
        class_denominator = (
            counts["baseline"] if denominator_mode == "baseline" else counts["union"]
        )
        class_ious = [
            match.iou
            for pair in pair_results
            for match in pair.matches
            if match.label == label
        ]
        class_confusions = [
            item for item in confusion_pairs if item["baseline_label"] == label
        ]
        class_summary.append(
            {
                "scope": "class",
                "scope_key": label,
                "class_label": label,
                "denominator_mode": denominator_mode,
                "numerator_matched_pairs": counts["matches"],
                "denominator_boxes": class_denominator,
                "consistency_rate": _round(_rate(counts["matches"], class_denominator)),
                "category_confusion_pair_count": len(class_confusions),
                **iou_quantiles(class_ious),
            }
        )

    photo_class_rows.sort(key=lambda item: (item["class_label"], item["peer_annotator"]))
    return {
        "photo_metric": photo_row,
        "photo_class_metrics": photo_class_rows,
        "class_metrics": class_summary,
        "confusion_pairs": confusion_pairs,
    }


def aggregate_batch_metrics(
    dataset: Dataset,
    photo_metric_rows: list[dict[str, Any]],
    all_photo_class_rows: list[dict[str, Any]],
    all_confusion_pairs: list[dict[str, Any]],
    all_matches: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate metric rows at the batch and class levels."""

    denominator_modes = sorted(
        {row["denominator_mode"] for row in photo_metric_rows} or {"baseline"}
    )
    denominator_mode = denominator_modes[0]
    photo_numerator = sum(int(row["numerator_matched_pairs"]) for row in photo_metric_rows)
    photo_denominator = sum(int(row["denominator_boxes"]) for row in photo_metric_rows)
    batch_row = {
        "scope": "batch",
        "scope_key": dataset.batch_id,
        "batch_id": dataset.batch_id,
        "denominator_mode": denominator_mode,
        "numerator_matched_pairs": photo_numerator,
        "denominator_boxes": photo_denominator,
        "consistency_rate": _round(_rate(photo_numerator, photo_denominator)),
        "photo_count": len(photo_metric_rows),
        "photos_with_comparison": sum(
            1 for row in photo_metric_rows if int(row["peer_annotator_count"]) > 0
        ),
        "category_confusion_pair_count": len(all_confusion_pairs),
        **iou_quantiles([float(row["iou"]) for row in all_matches]),
    }

    class_aggregates: dict[str, dict[str, int]] = defaultdict(
        lambda: {"numerator": 0, "denominator": 0, "confusions": 0}
    )
    for row in all_photo_class_rows:
        label = row["class_label"]
        class_aggregates[label]["numerator"] += int(row["numerator_matched_pairs"])
        class_aggregates[label]["denominator"] += int(row["denominator_boxes"])
    for item in all_confusion_pairs:
        class_aggregates[item["baseline_label"]]["confusions"] += 1
    class_rows: list[dict[str, Any]] = []
    for label in dataset.classes:
        counts = class_aggregates.get(label, {"numerator": 0, "denominator": 0, "confusions": 0})
        class_ious = [
            float(item["iou"]) for item in all_matches if item["label"] == label
        ]
        class_rows.append(
            {
                "scope": "class",
                "scope_key": label,
                "class_label": label,
                "denominator_mode": denominator_mode,
                "numerator_matched_pairs": counts["numerator"],
                "denominator_boxes": counts["denominator"],
                "consistency_rate": _round(_rate(counts["numerator"], counts["denominator"])),
                "category_confusion_pair_count": counts["confusions"],
                **iou_quantiles(class_ious),
            }
        )

    confusion_counts: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in all_confusion_pairs:
        confusion_counts[(item["baseline_label"], item["peer_label"])].append(item)
    confusion_summary = []
    for (baseline_label, peer_label), items in sorted(confusion_counts.items()):
        confusion_summary.append(
            {
                "baseline_label": baseline_label,
                "peer_label": peer_label,
                "pair_count": len(items),
                "photo_count": len({item["photo_id"] for item in items}),
                "photos": sorted({item["photo_id"] for item in items}),
                "baseline_annotators": sorted(
                    {item["baseline_annotator"] for item in items}
                ),
                "peer_annotators": sorted({item["peer_annotator"] for item in items}),
            }
        )

    return {
        "batch_metric": batch_row,
        "batch_class_metrics": class_rows,
        "confusion_summary": confusion_summary,
    }
