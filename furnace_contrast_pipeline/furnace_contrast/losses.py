from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config


def stable_sigmoid(x: np.ndarray) -> np.ndarray:
    return np.where(x >= 0.0, 1.0 / (1.0 + np.exp(-x)), np.exp(x) / (1.0 + np.exp(x)))


def softplus(x: np.ndarray) -> np.ndarray:
    return np.log1p(np.exp(-np.abs(x))) + np.maximum(x, 0.0)


def pair_similarity(embedding: np.ndarray, left: np.ndarray, right: np.ndarray) -> np.ndarray:
    return np.sum(embedding[left] * embedding[right], axis=1)


def select_hard_negative_weights(
    embedding: np.ndarray, pairs: dict[str, Any], cfg: Config
) -> tuple[np.ndarray, dict[str, Any]]:
    """Select closest negatives per anchor and apply category-aware reweighting."""
    neg_i = pairs["negative_i"]
    neg_j = pairs["negative_j"]
    pair_class = pairs["pair_class"]
    similarity = pair_similarity(embedding, neg_i, neg_j)
    count = len(neg_i)

    hard_mask = np.zeros(count, dtype=bool)
    fragment_count = int(embedding.shape[0])
    for anchor in range(fragment_count):
        candidates = np.flatnonzero((neg_i == anchor) | (neg_j == anchor))
        if candidates.size == 0:
            continue
        take = min(cfg.hard_per_anchor, int(candidates.size))
        ranked = candidates[np.argsort(-similarity[candidates], kind="stable")]
        hard_mask[ranked[:take]] = True

    weights = np.full(count, cfg.base_negative_weight, dtype=float)
    stats: dict[str, Any] = {
        "hard_selection": "top_{}_per_anchor_by_cosine".format(cfg.hard_per_anchor),
        "hard_pair_total": int(hard_mask.sum()),
        "pseudo_suppression_threshold": cfg.pseudo_suppression_threshold,
        "weight_config": {
            "base_negative_weight": cfg.base_negative_weight,
            "same_kiln_diff_defect": cfg.hard_weight_same_kiln_diff,
            "cross_kiln_diff_defect": cfg.hard_weight_cross_kiln_diff,
            "cross_kiln_same_defect_soft": cfg.pseudo_negative_weight,
            "cross_kiln_same_defect_suppressed": cfg.pseudo_suppressed_weight,
            "cross_kiln_same_normal": cfg.pseudo_negative_weight,
        },
        "same_kiln_diff_defect": 0,
        "cross_kiln_same_defect": 0,
        "cross_kiln_same_defect_soft": 0,
        "cross_kiln_same_defect_suppressed": 0,
        "cross_kiln_diff_defect": 0,
        "cross_kiln_same_normal": 0,
        "mean_similarity_same_kiln_diff_defect": None,
        "mean_similarity_cross_kiln_same_defect": None,
        "mean_similarity_hard_all": None,
    }

    def record_class(mask: np.ndarray, name: str, weight: float) -> None:
        indices = np.flatnonzero(mask)
        if indices.size:
            weights[indices] = weight
            stats[name] = int(indices.size)

    hard = hard_mask
    same_kiln_diff = hard & (pair_class == "same_kiln_diff_defect")
    cross_same_defect = hard & (pair_class == "cross_kiln_same_defect")
    cross_diff = hard & (pair_class == "cross_kiln_diff_defect")
    cross_same_normal = hard & (pair_class == "cross_kiln_same_normal")

    suppressed = cross_same_defect & (similarity >= cfg.pseudo_suppression_threshold)
    soft_pseudo = cross_same_defect & ~suppressed

    record_class(same_kiln_diff, "same_kiln_diff_defect", cfg.hard_weight_same_kiln_diff)
    record_class(cross_diff, "cross_kiln_diff_defect", cfg.hard_weight_cross_kiln_diff)
    record_class(soft_pseudo, "cross_kiln_same_defect_soft", cfg.pseudo_negative_weight)
    record_class(suppressed, "cross_kiln_same_defect_suppressed", cfg.pseudo_suppressed_weight)
    record_class(cross_same_normal, "cross_kiln_same_normal", cfg.pseudo_negative_weight)
    stats["cross_kiln_same_defect"] = int(cross_same_defect.sum())

    if np.any(same_kiln_diff):
        stats["mean_similarity_same_kiln_diff_defect"] = float(similarity[same_kiln_diff].mean())
    if np.any(cross_same_defect):
        stats["mean_similarity_cross_kiln_same_defect"] = float(similarity[cross_same_defect].mean())
    if np.any(hard):
        stats["mean_similarity_hard_all"] = float(similarity[hard].mean())

    stats["weighted_negative_weight_sum"] = float(weights.sum())
    return weights, stats


def contrastive_pair_loss(
    embedding: np.ndarray,
    pairs: dict[str, Any],
    cfg: Config,
    negative_weights: np.ndarray | None = None,
    need_grad: bool = True,
) -> tuple[float, np.ndarray | None, dict[str, float]]:
    """Temperature-scaled normalized pairwise contrastive loss and embedding gradient."""
    tau = cfg.temperature
    pos_i = pairs["positive_i"]
    pos_j = pairs["positive_j"]
    neg_i = pairs["negative_i"]
    neg_j = pairs["negative_j"]

    pos_similarity = pair_similarity(embedding, pos_i, pos_j)
    pos_per_pair = softplus(-pos_similarity / tau)
    loss_positive = float(pos_per_pair.mean()) if pos_i.size else 0.0

    neg_similarity = pair_similarity(embedding, neg_i, neg_j)
    neg_per_pair = softplus(neg_similarity / tau)
    if negative_weights is None:
        weights = np.ones_like(neg_similarity)
    else:
        weights = np.asarray(negative_weights, dtype=float)
    weight_sum = float(weights.sum())
    if neg_i.size and weight_sum > 0.0:
        loss_negative = float(np.sum(weights * neg_per_pair) / weight_sum)
    else:
        loss_negative = 0.0

    loss = loss_positive + cfg.negative_loss_weight * loss_negative
    components = {
        "loss_positive": loss_positive,
        "loss_negative": loss_negative,
        "positive_mean_similarity": float(pos_similarity.mean()) if pos_i.size else 0.0,
        "negative_mean_similarity": float(neg_similarity.mean()) if neg_i.size else 0.0,
    }

    if not need_grad:
        return loss, None, components

    d_embedding = np.zeros_like(embedding)
    if pos_i.size:
        d_pos_similarity = -stable_sigmoid(-pos_similarity / tau) / tau / float(pos_i.size)
        np.add.at(d_embedding, pos_i, d_pos_similarity[:, None] * embedding[pos_j])
        np.add.at(d_embedding, pos_j, d_pos_similarity[:, None] * embedding[pos_i])

    if neg_i.size and weight_sum > 0.0:
        d_neg_similarity = (
            cfg.negative_loss_weight
            * weights
            * stable_sigmoid(neg_similarity / tau)
            / tau
            / weight_sum
        )
        np.add.at(d_embedding, neg_i, d_neg_similarity[:, None] * embedding[neg_j])
        np.add.at(d_embedding, neg_j, d_neg_similarity[:, None] * embedding[neg_i])

    return loss, d_embedding, components


def pair_similarity_summary(embedding: np.ndarray, pairs: dict[str, Any]) -> dict[str, Any]:
    pos_sim = pair_similarity(embedding, pairs["positive_i"], pairs["positive_j"])
    neg_sim = pair_similarity(embedding, pairs["negative_i"], pairs["negative_j"])
    class_summary: dict[str, Any] = {}
    for class_name in (
        "same_kiln_diff_defect",
        "cross_kiln_same_defect",
        "cross_kiln_diff_defect",
        "cross_kiln_same_normal",
    ):
        mask = pairs["pair_class"] == class_name
        class_summary[class_name] = {
            "count": int(mask.sum()),
            "mean_similarity": float(neg_sim[mask].mean()) if np.any(mask) else None,
        }
    return {
        "positive_mean_similarity": float(pos_sim.mean()) if pos_sim.size else 0.0,
        "negative_mean_similarity": float(neg_sim.mean()) if neg_sim.size else 0.0,
        "negative_by_class": class_summary,
    }
