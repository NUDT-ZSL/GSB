"""需求 5/6：跨页缺损轮廓形状匹配与归属置信度分档。

匹配准则：端点位置对称、边走向连续（左右缘相对）、轮廓长度比例接近；
排除同页内轮廓误配。置信度综合竞争程度、形状相似度与端点残差，
分档：confirmed（确认拼合）/ review（待复核）/ unmatched（不匹配）。
"""

from __future__ import annotations

import math

import numpy as np

TIER_CONFIRMED = "confirmed"
TIER_REVIEW = "review"
TIER_UNMATCHED = "unmatched"


def _resample(profile: list, n: int = 64) -> np.ndarray:
    return np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(profile)), profile)


def contour_similarity(ca, cb, scale: float) -> dict:
    """两条缺损轮廓（异页、左右缘相对）的形状相似度与端点对齐残差。"""
    pa, pb = _resample(ca.depth_profile), _resample(cb.depth_profile)
    rms_mm = float(np.sqrt(np.mean((pa - pb) ** 2))) / scale
    shape_sim = math.exp(-rms_mm / 2.0)
    la = ca.length_px / scale
    lb = cb.length_px / scale
    length_ratio = min(la, lb) / max(la, lb) if max(la, lb) > 0 else 0.0
    residual_mm = (abs(ca.y_top - cb.y_top) + abs(ca.y_bottom - cb.y_bottom)) / scale
    similarity = shape_sim * (0.5 + 0.5 * length_ratio)
    return {"similarity": round(similarity, 4), "residual_mm": round(residual_mm, 4),
            "shape_sim": round(shape_sim, 4), "length_ratio": round(length_ratio, 4)}


def match_defects(measures: list, cfg) -> dict:
    """生成候选缺损匹配对、置信度与分档；同轮廓多页竞争时给出排序备选。"""
    scale = cfg.px_per_mm
    contours = []
    for pm in measures:
        for d in pm.defects:
            contours.append((pm.page_id, d))

    candidates = []
    for i in range(len(contours)):
        for j in range(len(contours)):
            if i == j:
                continue
            pa, ca = contours[i]
            pb, cb = contours[j]
            if pa == pb:
                continue  # 排除同页内轮廓误配
            if not (ca.edge == "right" and cb.edge == "left"):
                continue  # 边走向连续：右缘缺损对左缘缺损
            sim = contour_similarity(ca, cb, scale)
            if sim["residual_mm"] > cfg.defect_residual_max_mm:
                continue  # 端点位置不对称，剔除
            score = sim["similarity"] - 0.05 * sim["residual_mm"]
            candidates.append({
                "page_a": pa, "contour_a": ca.contour_id,
                "page_b": pb, "contour_b": cb.contour_id,
                "score": score, **sim,
            })

    def rival_score(cand):
        rivals = [c["score"] for c in candidates
                  if c is not cand and (c["contour_a"] == cand["contour_a"]
                                        or c["contour_b"] == cand["contour_b"])]
        return max(rivals) if rivals else 0.0

    for cand in candidates:
        margin = max(0.0, cand["score"] - rival_score(cand))
        conf = 0.7 * cand["similarity"] + 0.3 * min(1.0, margin)
        cand["confidence"] = round(min(1.0, conf), 4)
        cand["margin"] = round(margin, 4)
        if cand["confidence"] >= cfg.conf_confirmed:
            cand["tier"] = TIER_CONFIRMED
        elif cand["confidence"] >= cfg.conf_review:
            cand["tier"] = TIER_REVIEW
        else:
            cand["tier"] = TIER_UNMATCHED

    candidates.sort(key=lambda c: (-c["confidence"], -c["similarity"]))
    for idx, cand in enumerate(candidates):
        cand["pair_id"] = "DP%03d" % (idx + 1)
        cand["rank"] = idx + 1

    # 每条轮廓的备选列表（按置信度排序），无候选的轮廓标记不匹配
    alternates = {}
    for page_id, c in contours:
        alts = [cand for cand in candidates
                if cand["contour_a"] == c.contour_id or cand["contour_b"] == c.contour_id]
        alts.sort(key=lambda c2: -c2["confidence"])
        alternates[c.contour_id] = {
            "page_id": page_id, "edge": c.edge,
            "candidates": [{"pair_id": a["pair_id"], "confidence": a["confidence"],
                            "tier": a["tier"]} for a in alts],
            "tier": alts[0]["tier"] if alts else TIER_UNMATCHED,
        }

    return {"pairs": candidates, "contours": alternates}
