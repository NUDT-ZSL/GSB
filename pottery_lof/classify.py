"""Classify each ranked candidate as same-group rare or cross-type intrusion.

LOF is computed strictly inside the organizer's grouping (requirement 2).
For the attribution decision we additionally build a *global* neighborhood
in the same encoded space but with globally standardized numerics, so the
candidate can be compared against every vessel label in the table.  The
decision rests on the vessel-label distribution of that neighborhood, the
nearest same-label vs cross-label distances and the within-group LOF
density ratio, and every supporting neighbor id + distance is retained
(requirement 4).
"""

from __future__ import annotations
from collections import Counter
from typing import Any

import numpy as np

from .distances import deterministic_neighbor_order
from .encoding import FeatureBundle

VERDICT_MIXED = "different_type_mixed"
VERDICT_RARE = "same_group_rare"

VERDICT_ZH = {
    VERDICT_MIXED: "不同器型混入",
    VERDICT_RARE: "同组稀有纹饰",
}


def classify_candidates(
    candidates: list[dict[str, Any]],
    bundle_global: FeatureBundle,
    dist_global: np.ndarray,
    params: dict[str, Any],
) -> None:
    """Mutate each candidate in place, filling ``classification`` and basis."""
    cfg = params.get("classify", {})
    neighbor_k = int(cfg.get("neighbor_k", 8))
    dominance = float(cfg.get("cross_group_dominance", 0.6))
    close_ratio = float(cfg.get("cross_distance_ratio", 1.15))
    nearest_ratio = float(cfg.get("cross_nearest_ratio", 1.0))
    minority_ratio = float(cfg.get("minority_cross_ratio", 0.25))
    eps = float(params.get("distance", {}).get("eps", 1e-12))

    n_rows = bundle_global.matrix.shape[0]
    ck = max(1, min(neighbor_k, n_rows - 1)) if n_rows >= 2 else 0
    id_to_pos = bundle_global.id_to_pos()
    labels = bundle_global.vessel_labels

    diag = np.arange(n_rows)
    dist_global[diag, diag] = np.inf

    for candidate in candidates:
        shard_id = candidate["shard_id"]
        pos = id_to_pos.get(shard_id)
        if pos is None or ck == 0:
            candidate["classification"] = {
                "verdict": None,
                "verdict_zh": "无法判定",
                "rule": "RULE_NO_GLOBAL_NEIGHBORHOOD",
                "summary": "全局特征矩阵中找不到该陶片或样本不足，无法构造归属邻域",
            }
            candidate["classification_basis"] = None
            continue

        own_label = candidate.get("vessel_label") or labels[pos]
        row_dist = dist_global[pos]
        order = deterministic_neighbor_order(row_dist, ck)

        global_neighbors: list[dict[str, Any]] = []
        label_counter: Counter[str] = Counter()
        cross_neighbors: list[dict[str, Any]] = []
        same_neighbors: list[dict[str, Any]] = []
        for m, j in enumerate(order):
            j = int(j)
            neighbor_label = labels[j]
            record = {
                "rank": m + 1,
                "neighbor_id": bundle_global.row_ids[j],
                "neighbor_line": bundle_global.row_lines[j],
                "vessel_label": neighbor_label,
                "group": bundle_global.group_keys[j],
                "distance": float(row_dist[j]),
                "is_cross_label": neighbor_label != own_label,
            }
            global_neighbors.append(record)
            label_counter[neighbor_label] += 1
            if neighbor_label != own_label:
                cross_neighbors.append(record)
            else:
                same_neighbors.append(record)

        same_mask = np.array([labels[j] == own_label for j in range(n_rows)], dtype=bool)
        cross_mask = ~same_mask
        d_same_min = float(np.min(row_dist[same_mask])) if np.any(same_mask) else float("inf")
        d_cross_min = float(np.min(row_dist[cross_mask])) if np.any(cross_mask) else float("inf")
        nearest_global_distance = float(np.min(row_dist))

        nearest_cross_id = None
        if np.any(cross_mask):
            cross_positions = np.where(cross_mask)[0]
            best_cross = cross_positions[int(np.argmin(row_dist[cross_mask]))]
            nearest_cross_id = bundle_global.row_ids[int(best_cross)]

        cross_count = len(cross_neighbors)
        cross_ratio = cross_count / ck if ck else 0.0
        cross_same_distance_ratio = (
            d_cross_min / d_same_min if np.isfinite(d_cross_min) and d_same_min > eps else None
        )

        if cross_ratio >= dominance:
            if cross_same_distance_ratio is not None and cross_same_distance_ratio <= close_ratio:
                rule = "MIX_CROSS_DOMINANT_AND_CLOSE"
                verdict = VERDICT_MIXED
            else:
                rule = "MIX_CROSS_NEIGHBORHOOD_DOMINANT"
                verdict = VERDICT_MIXED
        elif (
            np.isfinite(d_cross_min)
            and np.isfinite(d_same_min)
            and d_cross_min <= d_same_min * nearest_ratio
            and cross_ratio >= minority_ratio
        ):
            rule = "MIX_NEAREST_NEIGHBOR_IS_CROSS_GROUP"
            verdict = VERDICT_MIXED
        else:
            rule = "RARE_OWN_VESSEL_PROFILE_DOMINATES"
            verdict = VERDICT_RARE

        distribution = {label: count for label, count in label_counter.most_common()}
        dominant_other = next((label for label, _ in label_counter.most_common() if label != own_label), None)

        if verdict == VERDICT_MIXED:
            supporting = cross_neighbors
            summary = (
                f"候选 {shard_id}（粗标器型={own_label}，组内LOF={candidate['lof']:.3f}）的全局 {ck} 近邻中 "
                f"{cross_count}/{ck} 属于其他器型（主要为 {dominant_other}，分布 {distribution}）；"
                f"最近异组距离={d_cross_min:.3f}，最近同组距离={d_same_min:.3f}，"
                f"距离比={cross_same_distance_ratio if cross_same_distance_ratio is not None else 'NA'}，"
                f"判定为不同器型混入。"
            )
        else:
            supporting = same_neighbors[: max(1, ck)]
            summary = (
                f"候选 {shard_id}（粗标器型={own_label}，组内LOF={candidate['lof']:.3f}）的全局 {ck} 近邻中 "
                f"{ck - cross_count}/{ck} 仍为同器型 {own_label}（分布 {distribution}）；"
                f"最近同组距离={d_same_min:.3f}，最近异组距离={d_cross_min:.3f}，"
                f"数值轮廓与同组一致、差异主要来自罕见纹饰编码，判定为同组稀有残片。"
            )

        basis = {
            "verdict": verdict,
            "verdict_zh": VERDICT_ZH[verdict],
            "rule": rule,
            "summary": summary,
            "own_vessel_label": own_label,
            "classification_neighbor_k": ck,
            "vessel_label_distribution": distribution,
            "dominant_other_label": dominant_other,
            "cross_neighbor_count": cross_count,
            "cross_neighbor_ratio": round(cross_ratio, 6),
            "nearest_global_distance": nearest_global_distance,
            "nearest_same_label_distance": None if not np.isfinite(d_same_min) else d_same_min,
            "nearest_cross_label_distance": None if not np.isfinite(d_cross_min) else d_cross_min,
            "nearest_cross_neighbor_id": nearest_cross_id,
            "cross_vs_same_distance_ratio": cross_same_distance_ratio,
            "within_group_lof": candidate["lof"],
            "within_group_robust_z": candidate["robust_z"],
            "global_neighbors": global_neighbors,
            "supporting_neighbors": [
                {
                    "neighbor_id": item["neighbor_id"],
                    "vessel_label": item["vessel_label"],
                    "distance": item["distance"],
                }
                for item in supporting
            ],
            "cross_support_ids": [item["neighbor_id"] for item in cross_neighbors],
            "same_group_support_ids": [item["neighbor_id"] for item in same_neighbors],
        }
        candidate["classification"] = {"verdict": verdict, "verdict_zh": VERDICT_ZH[verdict], "rule": rule}
        candidate["classification_basis"] = basis
        candidate["supporting_neighbors"] = basis["supporting_neighbors"]
