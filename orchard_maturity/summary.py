"""成熟度计数、二项近似置信区间与人工复核优先清单。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

Z_VALUES = {0.90: 1.6448536269514722, 0.95: 1.959963984540054, 0.99: 2.5758293035489004}


def binomial_proportion_ci(count: int, total: int, confidence: float = 0.95) -> dict[str, Any]:
    """对二项计数给出正态近似（Wald）置信区间。"""
    if total <= 0:
        return {
            "count": count,
            "total": total,
            "proportion": 0.0,
            "confidence": confidence,
            "method": "binomial_normal_approximation",
            "ci_low": 0.0,
            "ci_high": 0.0,
            "count_ci_low": 0,
            "count_ci_high": 0,
            "standard_error": 0.0,
        }
    p_hat = count / total
    z = Z_VALUES.get(confidence, Z_VALUES[0.95])
    se = math.sqrt(p_hat * (1.0 - p_hat) / total)
    low = max(0.0, p_hat - z * se)
    high = min(1.0, p_hat + z * se)
    return {
        "count": int(count),
        "total": int(total),
        "proportion": round(p_hat, 6),
        "confidence": confidence,
        "method": "binomial_normal_approximation",
        "z": z,
        "standard_error": round(se, 8),
        "ci_low": round(low, 6),
        "ci_high": round(high, 6),
        "count_ci_low": int(math.floor(low * total)),
        "count_ci_high": int(math.ceil(high * total)),
    }


def build_review_priority(
    chunk_ids: list[str],
    final_proba: np.ndarray,
    predicted: np.ndarray,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """识别早熟/过熟两侧相邻类别边界分块，按置信度升序生成复核优先清单。

    边界定义：最终分类概率的前两大类别恰为相邻成熟度阶段
    （早熟↔适熟 或 适熟↔过熟），且 top1-top2 间隔不超过
    ``final.boundary_margin``。置信度越低、优先级越高。
    """
    final_cfg = cfg["final"]
    boundary_margin = float(final_cfg["boundary_margin"])
    class_names = cfg["generator"]["class_names"]
    class_names_cn = cfg["generator"].get("class_names_cn", class_names)
    n_classes = len(class_names)

    review_items: list[dict[str, Any]] = []
    for i, chunk_id in enumerate(chunk_ids):
        order = np.argsort(-final_proba[i], kind="stable")
        top = int(order[0])
        second = int(order[1]) if order.size > 1 else top
        margin = float(final_proba[i, top] - final_proba[i, second])
        pair = sorted((top, second))
        is_adjacent = len(pair) == 2 and pair[1] - pair[0] == 1 and n_classes >= 3
        if not is_adjacent or margin > boundary_margin:
            continue
        if pair == [0, 1]:
            boundary_type = "early_ripe_boundary"
            boundary_type_cn = "早熟-适熟边界"
        else:
            boundary_type = "ripe_overripe_boundary"
            boundary_type_cn = "适熟-过熟边界"
        review_items.append({
            "chunk_index": int(i),
            "chunk_id": chunk_id,
            "pred_class": class_names[top],
            "pred_class_cn": class_names_cn[top],
            "confidence": round(float(final_proba[i, top]), 6),
            "margin": round(margin, 6),
            "second_class": class_names[second],
            "second_class_cn": class_names_cn[second],
            "boundary_type": boundary_type,
            "boundary_type_cn": boundary_type_cn,
            "probabilities": {
                class_names[k]: round(float(final_proba[i, k]), 6) for k in range(n_classes)
            },
        })

    review_items.sort(key=lambda item: (item["confidence"], item["margin"], item["chunk_id"]))
    for rank, item in enumerate(review_items, start=1):
        item["review_priority_rank"] = rank
    return review_items


def build_summary(
    chunk_ids: list[str],
    predicted: np.ndarray,
    final_proba: np.ndarray,
    low_confidence_mask: np.ndarray,
    review_items: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    class_names = cfg["generator"]["class_names"]
    class_names_cn = cfg["generator"].get("class_names_cn", class_names)
    min_count = int(cfg["final"]["min_class_count"])
    confidence_level = float(cfg["final"]["ci_confidence"])
    total = len(chunk_ids)

    class_summary: list[dict[str, Any]] = []
    for cls, name in enumerate(class_names):
        count = int(np.sum(predicted == cls))
        ci = binomial_proportion_ci(count, total, confidence_level)
        reliable = count >= min_count
        class_summary.append({
            "class_index": cls,
            "class": name,
            "class_cn": class_names_cn[cls],
            "count": count,
            "ci": ci,
            "min_stat_sample": min_count,
            "reliable": reliable,
            "unreliable_reason": None if reliable else (
                f"类别 {name}({class_names_cn[cls]}) 计数 {count} < 最小统计样本阈值 {min_count}，"
                "二项置信区间估计不可靠"
            ),
        })

    review_by_class: dict[str, int] = {name: 0 for name in class_names}
    review_by_boundary: dict[str, int] = {}
    for item in review_items:
        review_by_class[item["pred_class"]] = review_by_class.get(item["pred_class"], 0) + 1
        review_by_boundary[item["boundary_type"]] = review_by_boundary.get(item["boundary_type"], 0) + 1

    low_conf_count = int(np.sum(low_confidence_mask))
    return {
        "total_chunks": total,
        "ci_confidence": confidence_level,
        "min_class_count": min_count,
        "class_counts": class_summary,
        "review_total": len(review_items),
        "review_by_pred_class": review_by_class,
        "review_by_boundary_type": review_by_boundary,
        "low_confidence_total": low_conf_count,
        "low_confidence_threshold": float(cfg["final"]["low_conf_threshold"]),
        "unreliable_classes": [
            {"class": item["class"], "class_cn": item["class_cn"], "count": item["count"]}
            for item in class_summary if not item["reliable"]
        ],
    }
