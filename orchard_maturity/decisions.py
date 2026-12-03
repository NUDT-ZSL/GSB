"""伪标签采纳/剔除的规则判定。"""

from __future__ import annotations

from typing import Any

import numpy as np

RULE_ACCEPT_AND = "ACCEPT_CONFIDENCE_AND_AGREEMENT"
RULE_ACCEPT_CONF_ONLY = "ACCEPT_CONFIDENCE_ONLY"
RULE_ACCEPT_BOUNDARY_STRICT = "ACCEPT_BOUNDARY_STRICT_CONF_AND_AGREEMENT"
RULE_REJECT_LOW_CONF = "REJECT_LOW_PROP_CONFIDENCE"
RULE_REJECT_DISAGREE = "REJECT_PROB_DISTRIBUTION_DISAGREEMENT"
RULE_REJECT_BOTH = "REJECT_LOW_CONFIDENCE_AND_HIGH_DISAGREEMENT"
RULE_REJECT_BOUNDARY_LOW_CONF = "REJECT_BOUNDARY_LOW_PROP_CONFIDENCE"
RULE_REJECT_BOUNDARY_BOTH = "REJECT_BOUNDARY_LOW_CONF_AND_HIGH_DISAGREE"


def total_variation_disagreement(prob_a: np.ndarray, prob_b: np.ndarray) -> float:
    """两个类概率分布的总变差距离（0 完全一致，1 完全分歧）。"""
    return float(0.5 * np.abs(prob_a - prob_b).sum())


def evaluate_chunk(
    *,
    chunk_index: int,
    chunk_id: str,
    prop_proba: np.ndarray,
    clf_proba: np.ndarray,
    cfg: dict[str, Any],
    round_no: int,
    seed_clf_proba: np.ndarray | None = None,
) -> dict[str, Any]:
    """对单个无标注分块产出采纳/剔除记录。

    传播置信度 = 传播最大类概率 - 次大类概率；
    分歧度 = 传播分布与当轮分类器概率分布的总变差距离。
    """
    pseudo_cfg = cfg["pseudo"]
    conf_min = float(pseudo_cfg["conf_min"])
    disagree_max = float(pseudo_cfg["disagree_max"])
    boundary_conf_min = pseudo_cfg.get("boundary_conf_min")
    boundary_conf_min = float(boundary_conf_min) if boundary_conf_min is not None else None
    rule_mode = str(pseudo_cfg.get("rule_mode", "and"))
    class_names = cfg["generator"]["class_names"]
    class_names_cn = cfg["generator"].get("class_names_cn", class_names)

    prop_order = np.argsort(-prop_proba, kind="stable")
    prop_top = int(prop_order[0])
    prop_second = int(prop_order[1]) if prop_order.size > 1 else prop_top
    confidence = float(prop_proba[prop_top] - prop_proba[prop_second])
    disagreement = total_variation_disagreement(prop_proba, clf_proba)
    seed_disagreement = (
        total_variation_disagreement(prop_proba, seed_clf_proba)
        if seed_clf_proba is not None else None
    )
    clf_top = int(np.argmax(clf_proba))

    top_pair = sorted((prop_top, prop_second))
    is_ordinal_boundary = (
        len(top_pair) == 2
        and top_pair[1] - top_pair[0] == 1
        and len(class_names) >= 3
    )
    effective_conf_min = conf_min
    if is_ordinal_boundary and boundary_conf_min is not None:
        effective_conf_min = max(conf_min, boundary_conf_min)

    conf_ok = confidence >= effective_conf_min
    disagree_ok = disagreement <= disagree_max

    if rule_mode == "conf_only":
        accepted = conf_ok
        if accepted:
            rule = RULE_ACCEPT_CONF_ONLY
        elif not conf_ok:
            rule = RULE_REJECT_LOW_CONF
        else:  # pragma: no cover - conf_only 下不会进入
            rule = RULE_REJECT_LOW_CONF
    else:
        accepted = conf_ok and disagree_ok
        if accepted:
            rule = RULE_ACCEPT_BOUNDARY_STRICT if is_ordinal_boundary and boundary_conf_min is not None \
                and effective_conf_min > conf_min else RULE_ACCEPT_AND
        elif not conf_ok and not disagree_ok:
            if is_ordinal_boundary and boundary_conf_min is not None and effective_conf_min > conf_min:
                rule = RULE_REJECT_BOUNDARY_BOTH
            else:
                rule = RULE_REJECT_BOTH
        elif not conf_ok:
            if is_ordinal_boundary and boundary_conf_min is not None and effective_conf_min > conf_min:
                rule = RULE_REJECT_BOUNDARY_LOW_CONF
            else:
                rule = RULE_REJECT_LOW_CONF
        else:
            rule = RULE_REJECT_DISAGREE

    return {
        "round": round_no,
        "chunk_index": int(chunk_index),
        "chunk_id": chunk_id,
        "decision": "accept" if accepted else "reject",
        "rule": rule,
        "rule_description": _rule_description(rule, conf_min, disagree_max, boundary_conf_min),
        "pseudo_label": prop_top if accepted else None,
        "pseudo_class": class_names[prop_top] if accepted else None,
        "pseudo_class_cn": class_names_cn[prop_top] if accepted else None,
        "confidence": round(confidence, 6),
        "disagreement": round(disagreement, 6),
        "seed_classifier_disagreement": (
            round(seed_disagreement, 6) if seed_disagreement is not None else None
        ),
        "disagreement_basis": str(pseudo_cfg.get("disagreement_basis", "current")),
        "prop_pred_class": class_names[prop_top],
        "prop_pred_class_cn": class_names_cn[prop_top],
        "prop_top_prob": round(float(prop_proba[prop_top]), 6),
        "prop_second_prob": round(float(prop_proba[prop_second]), 6),
        "clf_pred_class": class_names[clf_top],
        "clf_pred_class_cn": class_names_cn[clf_top],
        "clf_top_prob": round(float(clf_proba[clf_top]), 6),
        "ordinal_boundary_candidate": bool(is_ordinal_boundary),
        "effective_conf_min": effective_conf_min,
        "thresholds": {
            "conf_min": conf_min,
            "disagree_max": disagree_max,
            "boundary_conf_min": boundary_conf_min,
            "rule_mode": rule_mode,
            "disagreement_basis": str(pseudo_cfg.get("disagreement_basis", "current")),
        },
    }


def _rule_description(rule: str, conf_min: float, disagree_max: float,
                       boundary_conf_min: float | None) -> str:
    descriptions = {
        RULE_ACCEPT_AND: (
            f"传播置信度 >= {conf_min} 且概率分歧度 <= {disagree_max}，采纳为伪标签"
        ),
        RULE_ACCEPT_CONF_ONLY: f"传播置信度 >= {conf_min}，采纳为伪标签",
        RULE_ACCEPT_BOUNDARY_STRICT: (
            f"位于相邻成熟度边界，传播置信度 >= 边界严格门槛 "
            f"{boundary_conf_min} 且分歧度 <= {disagree_max}，采纳为伪标签"
        ),
        RULE_REJECT_LOW_CONF: (
            f"传播置信度低于阈值 {conf_min}，最大/次大类概率未拉开，剔除"
        ),
        RULE_REJECT_BOUNDARY_LOW_CONF: (
            f"位于早熟/适熟或适熟/过熟边界，传播置信度低于边界严格门槛 "
            f"{boundary_conf_min}，边界判定不可靠，剔除"
        ),
        RULE_REJECT_DISAGREE: (
            f"传播分布与分类器分布分歧度高于阈值 {disagree_max}，剔除"
        ),
        RULE_REJECT_BOTH: (
            f"传播置信度低于 {conf_min} 且分歧度高于 {disagree_max}，剔除"
        ),
        RULE_REJECT_BOUNDARY_BOTH: (
            f"边界分块传播置信度低于 {boundary_conf_min} 且分歧度高于 {disagree_max}，剔除"
        ),
    }
    return descriptions[rule]
