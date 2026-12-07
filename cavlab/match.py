"""频带能量观测向量与空蚀形态参考模板的匹配评分。

观测向量 r = 各特征频带能量占总能量比例（与模板 expected_ratio 同序）。
综合得分 = 余弦形状相似度 × 频带覆盖置信度：
    cosine = r·t / (||r|| ||t||)
    coverage = clip(Σ r_b / feature_mass_floor, 0, 1)
覆盖置信度避免“能量几乎全部在特征频带之外”的样本被噪声形状强行匹配。
若最高得分仍低于 lower_threshold，输出 UNDETERMINED 候选而非强制选择。
"""

from __future__ import annotations

from typing import Any

import numpy as np


def load_templates(path: str) -> dict[str, Any]:
    import json
    from pathlib import Path

    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _cosine(obs: np.ndarray, template: np.ndarray) -> float:
    denom = float(np.linalg.norm(obs) * np.linalg.norm(template))
    if denom <= 1e-300:
        return 0.0
    return float(np.dot(obs, template) / denom)


def match_observation(ratios: list[float], templates: dict[str, Any], cfg: dict[str, Any],
                     silent: bool = False, energy_reason: str | None = None) -> dict[str, Any]:
    """对单个测点-工况观测向量执行模板匹配。"""
    match_cfg = cfg["match"]
    band_ids = [band["band_id"] for band in templates["bands"]]
    threshold = float(match_cfg["lower_threshold"])
    mass_floor = float(match_cfg["feature_mass_floor"])
    reason_ratio = float(match_cfg["reason_ratio"])
    top_reasons = int(match_cfg["top_reason_bands"])
    undetermined = match_cfg["undetermined_label"]

    if silent:
        ranking = []
        for template in templates["morphologies"]:
            ranking.append({
                "template_id": template["template_id"],
                "template_name": template["name"],
                "grade": template["grade"],
                "grade_name": template["grade_name"],
                "grade_rank": template["grade_rank"],
                "score": None,
                "cosine_similarity": None,
                "coverage_confidence": None,
                "reason_band_ids": [],
                "reason_detail": "静默/极低能量段，占比以约定标记代替，不参与数值匹配",
            })
        return {
            "decision": undetermined,
            "decision_name": match_cfg["undetermined_name"],
            "status": "INDETERMINATE",
            "reason_code": energy_reason or cfg["silence"]["reason_code"],
            "lower_threshold": threshold,
            "observation_band_ids": band_ids,
            "observation_vector": None,
            "feature_mass": None,
            "best_score": None,
            "ranking": ranking,
            "grade_candidates": [],
            "selected_template_id": None,
            "selected_grade": None,
        }

    obs = np.asarray(ratios, dtype=np.float64)
    feature_mass = float(obs.sum())
    coverage = float(min(1.0, max(0.0, feature_mass / mass_floor)))

    ranking = []
    for template in templates["morphologies"]:
        target = np.asarray(template["expected_ratio"], dtype=np.float64)
        cosine = _cosine(obs, target)
        score = cosine * coverage
        contribution = obs * target
        order = np.argsort(-contribution)
        reason_bands: list[str] = []
        for index in order[:top_reasons]:
            if contribution[index] > 0 and obs[index] >= reason_ratio:
                reason_bands.append(band_ids[int(index)])
        if not reason_bands:
            for index in order[:top_reasons]:
                if contribution[index] > 0:
                    reason_bands.append(band_ids[int(index)])
        ranking.append({
            "template_id": template["template_id"],
            "template_name": template["name"],
            "grade": template["grade"],
            "grade_name": template["grade_name"],
            "grade_rank": template["grade_rank"],
            "score": float(score),
            "cosine_similarity": float(cosine),
            "coverage_confidence": coverage,
            "contribution_by_band": {
                band_ids[i]: float(contribution[i]) for i in range(len(band_ids))
            },
            "reason_band_ids": reason_bands,
        })

    ranking.sort(key=lambda item: (-(item["score"] if item["score"] is not None else -1.0),
                                  item["grade_rank"]))
    best = ranking[0]

    grade_candidates = sorted(
        (item for item in ranking if item["grade"] != "G0_NORMAL"),
        key=lambda item: -item["score"],
    )
    control_candidates = [item for item in ranking if item["grade"] == "G0_NORMAL"]

    if best["score"] >= threshold:
        decision = best["grade"]
        return {
            "decision": decision,
            "decision_name": best["grade_name"],
            "status": "MATCHED",
            "reason_code": None,
            "lower_threshold": threshold,
            "observation_band_ids": band_ids,
            "observation_vector": [float(value) for value in obs],
            "feature_mass": feature_mass,
            "coverage_confidence": coverage,
            "best_score": best["score"],
            "ranking": ranking,
            "grade_candidates": grade_candidates,
            "control_candidates": control_candidates,
            "selected_template_id": best["template_id"],
            "selected_grade": best["grade"],
            "selected_reason_band_ids": best["reason_band_ids"],
        }

    undetermined_entry = {
        "template_id": undetermined,
        "template_name": match_cfg["undetermined_name"],
        "grade": undetermined,
        "grade_name": "无法判定候选",
        "grade_rank": 99,
        "score": best["score"],
        "cosine_similarity": best["cosine_similarity"],
        "coverage_confidence": coverage,
        "reason_band_ids": [],
        "reason_detail": f"最高模板得分 {best['score']:.4f} 低于判定下限 {threshold:.2f}",
    }
    return {
        "decision": undetermined,
        "decision_name": match_cfg["undetermined_name"],
        "status": "INDETERMINATE",
        "reason_code": "ALL_TEMPLATES_BELOW_LOWER_LIMIT",
        "lower_threshold": threshold,
        "observation_band_ids": band_ids,
        "observation_vector": [float(value) for value in obs],
        "feature_mass": feature_mass,
        "coverage_confidence": coverage,
        "best_score": best["score"],
        "ranking": ranking,
        "undetermined_candidate": undetermined_entry,
        "grade_candidates": grade_candidates,
        "control_candidates": control_candidates,
        "selected_template_id": None,
        "selected_grade": None,
        "selected_reason_band_ids": [],
    }
