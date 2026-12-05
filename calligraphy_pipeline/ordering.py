from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import erode_mask


STROKE_COLORS = [
    (230, 57, 70),
    (29, 127, 224),
    (28, 160, 90),
    (245, 166, 35),
    (142, 68, 173),
    (0, 174, 180),
    (214, 84, 164),
    (120, 90, 40),
]


def principal_axis_degrees(mask: np.ndarray) -> float:
    coords = np.argwhere(mask.astype(bool))
    if len(coords) < 2:
        return 0.0
    points = coords[:, ::-1].astype(np.float64)
    centered = points - points.mean(axis=0)
    covariance = np.cov(centered.T)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    vector = eigenvectors[:, int(np.argmax(eigenvalues))]
    return float(np.mod(np.rad2deg(np.arctan2(vector[1], vector[0])), 180.0))


def evaluate_order(
    stroke_masks: np.ndarray,
    stroke_order: np.ndarray,
    restored: np.ndarray,
    mix: np.ndarray,
    analysis: dict[str, Any],
) -> dict[str, Any]:
    count = int(stroke_masks.shape[0])
    min_overlap = int(analysis.get("order_min_overlap_pixels", 24))
    color_margin = float(analysis.get("order_color_margin_gray", 5.0))

    items: list[dict[str, Any]] = []
    union_all = np.any(stroke_masks > 0, axis=0)
    for index in range(count):
        mask = stroke_masks[index].astype(bool)
        other_union = np.any(np.delete(stroke_masks, index, axis=0) > 0, axis=0) if count > 1 else np.zeros_like(mask)
        reference_region = mask & ~other_union
        if int(reference_region.sum()) < 50:
            reference_region = mask
        reference_gray = float(np.median(restored[reference_region]))
        reference_mix = float(np.median(mix[reference_region]))
        items.append(
            {
                "row_index": index,
                "stroke_id": index + 1,
                "order": int(stroke_order[index]),
                "mask": mask,
                "reference_gray": reference_gray,
                "reference_mix": reference_mix,
                "axis_deg": principal_axis_degrees(mask),
                "color": STROKE_COLORS[index % len(STROKE_COLORS)],
                "area": int(mask.sum()),
            }
        )

    checklist: list[dict[str, Any]] = []
    reversed_stroke_ids: list[int] = []
    reversed_pairs: list[list[int]] = []
    judgeable_pairs = 0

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
                        "reference_gray_earlier": None,
                        "reference_gray_later": None,
                        "overlap_median_gray": None,
                        "color_margin_gray": None,
                    }
                )
                checklist.append(row)
                continue

            overlap_core = erode_mask(overlap, iterations=1)
            if int(overlap_core.sum()) >= 20:
                sampling_region = overlap_core
            else:
                sampling_region = overlap
            observed_gray = float(np.median(restored[sampling_region]))

            if left["order"] < right["order"]:
                earlier, later = left, right
            else:
                earlier, later = right, left

            distance_earlier = abs(observed_gray - earlier["reference_gray"])
            distance_later = abs(observed_gray - later["reference_gray"])
            inferred_top = earlier if distance_earlier < distance_later else later
            margin = abs(distance_earlier - distance_later)

            row.update(
                {
                    "earlier_stroke_id": earlier["stroke_id"],
                    "later_stroke_id": later["stroke_id"],
                    "expected_coverage_direction": f"order {earlier['order']} -> order {later['order']}",
                    "reference_gray_earlier": round(earlier["reference_gray"], 3),
                    "reference_gray_later": round(later["reference_gray"], 3),
                    "overlap_median_gray": round(observed_gray, 3),
                    "distance_to_earlier_gray": round(distance_earlier, 3),
                    "distance_to_later_gray": round(distance_later, 3),
                    "color_margin_gray": round(margin, 3),
                    "observed_top_stroke_id": inferred_top["stroke_id"],
                    "observed_coverage_direction": (
                        f"stroke {inferred_top['stroke_id']} covers the intersection band"
                    ),
                    "coverage_fit_score": round(
                        float(np.exp(-min(min(distance_earlier, distance_later), 60.0) / 12.0)), 4
                    ),
                }
            )

            if margin < color_margin:
                row.update(
                    {
                        "status": "UNJUDGEABLE",
                        "code": "UNJUDGEABLE",
                        "reason": "重叠带墨色与两侧参考墨色差异过小，覆盖方向证据不足",
                    }
                )
            elif inferred_top["stroke_id"] == later["stroke_id"]:
                judgeable_pairs += 1
                row.update(
                    {
                        "status": "CONSISTENT",
                        "code": "OK",
                        "reason": "后写笔画的墨色与交界带观测一致，覆盖方向与笔顺一致",
                    }
                )
            else:
                judgeable_pairs += 1
                row.update(
                    {
                        "status": "REVERSED",
                        "code": "E_ORDER_REVERSED",
                        "reason": "交界带墨色更接近标注为前写的笔画，覆盖方向与笔顺相反",
                    }
                )
                reversed_stroke_ids.append(int(later["stroke_id"]))
                reversed_pairs.append([int(earlier["stroke_id"]), int(later["stroke_id"])])

            checklist.append(row)

    reversed_stroke_ids = sorted(set(reversed_stroke_ids))
    overall_status = "HAS_REVERSED_ORDER" if reversed_stroke_ids else "OK"
    return {
        "status": overall_status,
        "code": "E_ORDER_REVERSED" if reversed_stroke_ids else "OK",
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
