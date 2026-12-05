from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import erode_mask
from .ordering import STROKE_COLORS, principal_axis_degrees


def evaluate_order_composite(
    stroke_masks: np.ndarray,
    stroke_order: np.ndarray,
    restored: np.ndarray,
    mix: np.ndarray,
    analysis: dict[str, Any],
) -> dict[str, Any]:
    """Verify chronological coverage with a source-over compositing model.

    For an isolated core pixel of stroke k, the notch-restored intensity is
    approximately ``I_k = q * P + (1-q) * C_k`` where ``q=1-alpha`` and P is
    paper intensity.  If stroke A is painted over stroke B, the overlap median
    is predicted by ``I_A + q * (P - I_B)``.  The residual q is fitted
    deterministically from all overlapping pairs without using order truth.
    """
    count = int(stroke_masks.shape[0])
    min_overlap = int(analysis.get("order_min_overlap_pixels", 24))
    min_pair_only = int(analysis.get("order_pair_only_min_pixels", 24))
    max_model_error = float(analysis.get("order_model_max_error_gray", 14.0))
    min_model_margin = float(analysis.get("order_model_min_margin_gray", 2.0))
    paper_percentile = float(analysis.get("order_paper_percentile", 98.0))
    paper_reference = float(np.percentile(restored, paper_percentile))

    items: list[dict[str, Any]] = []
    for index in range(count):
        mask = stroke_masks[index].astype(bool)
        other_union = (
            np.any(np.delete(stroke_masks, index, axis=0) > 0, axis=0)
            if count > 1
            else np.zeros_like(mask)
        )
        reference_region = mask & ~other_union
        if int(reference_region.sum()) < 50:
            reference_region = mask
        items.append(
            {
                "row_index": index,
                "stroke_id": index + 1,
                "order": int(stroke_order[index]),
                "mask": mask,
                "reference_gray": float(np.median(restored[reference_region])),
                "reference_mix": float(np.median(mix[reference_region])),
                "axis_deg": principal_axis_degrees(mask),
                "color": STROKE_COLORS[index % len(STROKE_COLORS)],
                "area": int(mask.sum()),
            }
        )

    pair_records: list[dict[str, Any]] = []
    checklist: list[dict[str, Any]] = []
    for first in range(count):
        for second in range(first + 1, count):
            left = items[first]
            right = items[second]
            overlap = left["mask"] & right["mask"]
            overlap_count = int(overlap.sum())
            row: dict[str, Any] = {
                "pair": [left["stroke_id"], right["stroke_id"]],
                "stroke_a": left["stroke_id"],
                "stroke_b": right["stroke_id"],
                "order_a": left["order"],
                "order_b": right["order"],
                "overlap_pixels": overlap_count,
                "axis_angle_a_deg": round(left["axis_deg"], 2),
                "axis_angle_b_deg": round(right["axis_deg"], 2),
            }

            if overlap_count < min_overlap:
                row.update(
                    {
                        "status": "UNJUDGEABLE",
                        "code": "UNJUDGEABLE",
                        "reason": "两张笔画掩码无有效重叠区域，不能凭空判定覆盖关系",
                        "observed_top_stroke_id": None,
                        "expected_later_stroke_id": None,
                    }
                )
                checklist.append(row)
                continue

            third_union = (
                np.any(np.delete(stroke_masks, [first, second], axis=0) > 0, axis=0)
                if count > 2
                else np.zeros_like(overlap)
            )
            pair_only = overlap & ~third_union
            sampling_region = pair_only if int(pair_only.sum()) >= min_pair_only else overlap
            sampling_basis = "pair_only" if int(pair_only.sum()) >= min_pair_only else "full_pair_intersection"
            core_region = erode_mask(sampling_region, iterations=1)
            if int(core_region.sum()) >= 20:
                sampling_region = core_region
            observed_gray = float(np.median(restored[sampling_region]))

            pair_records.append(
                {
                    "first_row": first,
                    "second_row": second,
                    "observed_gray": observed_gray,
                    "left_reference": left["reference_gray"],
                    "right_reference": right["reference_gray"],
                    "sampling_pixels": int(sampling_region.sum()),
                    "sampling_basis": sampling_basis,
                }
            )
            row.update(
                {
                    "sampling_pixels": int(sampling_region.sum()),
                    "sampling_basis": sampling_basis,
                    "overlap_median_gray": round(observed_gray, 3),
                    "reference_gray_a": round(left["reference_gray"], 3),
                    "reference_gray_b": round(right["reference_gray"], 3),
                }
            )
            checklist.append(row)

    q_grid = np.round(np.arange(0.015, 0.1201, 0.005), 4)
    q_sse: list[dict[str, float]] = []
    best_q = float(q_grid[0])
    best_sse = float("inf")
    for q in q_grid:
        sse = 0.0
        for record in pair_records:
            pred_left_top = record["left_reference"] + q * (record["right_reference"] - paper_reference)
            pred_right_top = record["right_reference"] + q * (record["left_reference"] - paper_reference)
            error = min(
                abs(record["observed_gray"] - pred_left_top),
                abs(record["observed_gray"] - pred_right_top),
            )
            sse += error * error
        q_sse.append({"q_residual": float(q), "sum_squared_error": round(float(sse), 6)})
        if sse < best_sse:
            best_sse = float(sse)
            best_q = float(q)

    reversed_stroke_ids: list[int] = []
    reversed_pairs: list[list[int]] = []
    judgeable_pairs = 0
    for row in checklist:
        if row.get("status") == "UNJUDGEABLE":
            continue
        pair = row["pair"]
        record = next(item for item in pair_records if [items[item["first_row"]]["stroke_id"], items[item["second_row"]]["stroke_id"]] == pair)
        first_item = items[record["first_row"]]
        second_item = items[record["second_row"]]
        q = best_q
        pred_left_top = record["left_reference"] + q * (record["right_reference"] - paper_reference)
        pred_right_top = record["right_reference"] + q * (record["left_reference"] - paper_reference)
        error_left = abs(record["observed_gray"] - pred_left_top)
        error_right = abs(record["observed_gray"] - pred_right_top)
        inferred_top = first_item if error_left < error_right else second_item
        model_margin = abs(error_left - error_right)
        best_error = min(error_left, error_right)

        if first_item["order"] < second_item["order"]:
            earlier, later = first_item, second_item
        else:
            earlier, later = second_item, first_item

        row.update(
            {
                "earlier_stroke_id": earlier["stroke_id"],
                "later_stroke_id": later["stroke_id"],
                "order_a": first_item["order"],
                "order_b": second_item["order"],
                "expected_coverage_direction": f"order {earlier['order']} -> order {later['order']}",
                "reference_gray_earlier": round(earlier["reference_gray"], 3),
                "reference_gray_later": round(later["reference_gray"], 3),
                "distance_to_earlier_gray": round(abs(record["observed_gray"] - earlier["reference_gray"]), 3),
                "distance_to_later_gray": round(abs(record["observed_gray"] - later["reference_gray"]), 3),
                "stack_model": {
                    "paper_reference_gray": round(paper_reference, 3),
                    "q_residual": round(q, 4),
                    "pred_if_stroke_a_top": round(pred_left_top, 3),
                    "pred_if_stroke_b_top": round(pred_right_top, 3),
                    "error_if_a_top": round(error_left, 3),
                    "error_if_b_top": round(error_right, 3),
                    "model_margin_gray": round(model_margin, 3),
                    "best_model_error_gray": round(best_error, 3),
                },
                "color_margin_gray": round(model_margin, 3),
                "observed_top_stroke_id": inferred_top["stroke_id"],
                "observed_coverage_direction": f"stroke {inferred_top['stroke_id']} matches source-over stacking model",
                "coverage_fit_score": round(float(np.exp(-best_error / 12.0)), 4),
            }
        )

        if best_error > max_model_error or model_margin < min_model_margin:
            row.update(
                {
                    "status": "UNJUDGEABLE",
                    "code": "UNJUDGEABLE",
                    "reason": "合成叠合模型拟合误差或方向间距不足，覆盖关系不可判",
                }
            )
            continue

        judgeable_pairs += 1
        if inferred_top["stroke_id"] == later["stroke_id"]:
            row.update(
                {
                    "status": "CONSISTENT",
                    "code": "OK",
                    "reason": "交界带符合后写笔画在上的源覆盖合成预测，覆盖方向与笔顺一致",
                }
            )
        else:
            row.update(
                {
                    "status": "REVERSED",
                    "code": "E_ORDER_REVERSED",
                    "reason": "交界带符合标注为前写的笔画在上的合成预测，覆盖方向与笔顺相反",
                }
            )
            reversed_stroke_ids.append(int(later["stroke_id"]))
            reversed_pairs.append([int(earlier["stroke_id"]), int(later["stroke_id"])])

    reversed_stroke_ids = sorted(set(reversed_stroke_ids))
    return {
        "status": "HAS_REVERSED_ORDER" if reversed_stroke_ids else "OK",
        "code": "E_ORDER_REVERSED" if reversed_stroke_ids else "OK",
        "method": "compositing_aware_pair_verification",
        "stack_model_fit": {
            "paper_reference_gray": round(paper_reference, 3),
            "fitted_q_residual": round(best_q, 4),
            "q_search_grid": [float(v) for v in q_grid],
            "q_sse": q_sse,
            "best_sse": round(best_sse, 6),
        },
        "checklist": checklist,
        "reversed_stroke_ids": reversed_stroke_ids,
        "reversed_pairs": reversed_pairs,
        "judgeable_pair_count": judgeable_pairs,
        "unjudgeable_pair_count": sum(1 for row in checklist if row["status"] == "UNJUDGEABLE"),
        "stroke_references": [
            {
                "stroke_id": item["stroke_id"],
                "order": item["order"],
                "area": item["area"],
                "reference_gray": round(item["reference_gray"], 3),
                "reference_mix": round(item["reference_mix"], 6),
                "axis_deg": round(item["axis_deg"], 2),
                "color_hex": "#%02x%02x%02x" % item["color"],
            }
            for item in items
        ],
    }
