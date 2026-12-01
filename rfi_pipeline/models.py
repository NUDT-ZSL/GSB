"""固定权重轻量模型加载、概率推断与模型间分歧度量化。"""

import math

LABELS = ["ASTRO", "RFI"]
SCHEMA_VERSION = 1


def load_model(path, payload):
    """payload 为已读取的 JSON 字典；返回规范化模型描述。"""
    return {
        "name": payload["name"],
        "version": payload["version"],
        "schema": payload.get("schema", SCHEMA_VERSION),
        "weights": [float(w) for w in payload["weights"]],
        "bias": float(payload["bias"]),
        "compatible_catalog_versions": list(payload.get("compatible_catalog_versions", [])),
        "path": path,
    }


def predict_proba(model, feats):
    """logistic 模型，输出归一化的 [P(ASTRO), P(RFI)] 概率向量。"""
    z = sum(w * f for w, f in zip(model["weights"], feats)) + model["bias"]
    p_rfi = 1.0 / (1.0 + math.exp(-z))
    p_astro = 1.0 - p_rfi
    total = p_astro + p_rfi
    return [p_astro / total, p_rfi / total]


def predict_label(probs):
    return LABELS[0] if probs[0] >= probs[1] else LABELS[1]


def disagreement(probs_per_model, labels_per_model, threshold):
    """分歧度指标，区分两种情形：
    - LABEL_CONFLICT：模型间预测标签不同（score=1.0）
    - PROB_DIVERGENCE：标签相同但 P(ASTRO) 最大差距超过阈值
    - CONSENSUS：其余
    """
    p_astro = [p[0] for p in probs_per_model]
    spread = max(p_astro) - min(p_astro)
    label_conflict = len(set(labels_per_model)) > 1
    if label_conflict:
        score, dtype = 1.0, "LABEL_CONFLICT"
    elif spread >= threshold:
        score, dtype = spread, "PROB_DIVERGENCE"
    else:
        score, dtype = spread, "CONSENSUS"
    return {
        "score": round(score, 6),
        "type": dtype,
        "label_conflict": label_conflict,
        "prob_spread": round(spread, 6),
        "high": score >= threshold,
    }
