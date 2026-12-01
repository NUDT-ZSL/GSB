from __future__ import annotations

import numpy as np

from .model import (
    ModelParams,
    expand_to_total_classes,
    flatten_params,
    forward,
    unflatten_params,
)


def estimate_fisher(
    old_params: ModelParams,
    x_unlabeled: np.ndarray,
    total_classes: int,
    temperature: float = 1.0,
    label_smoothing: float = 0.0,
) -> tuple[ModelParams, dict[str, float]]:
    batch = x_unlabeled.shape[0]
    logits, cache = forward(old_params, x_unlabeled)
    scaled = logits / temperature
    shifted = scaled - np.max(scaled, axis=1, keepdims=True)
    probs = np.exp(shifted)
    probs /= np.sum(probs, axis=1, keepdims=True)
    if label_smoothing > 0.0:
        probs = (1.0 - label_smoothing) * probs + label_smoothing / probs.shape[1]

    x = cache["x"]
    z1 = cache["z1"]
    h1 = cache["h1"]
    fisher_w1 = np.zeros_like(old_params.w1)
    fisher_b1 = np.zeros_like(old_params.b1)
    fisher_w2 = np.zeros_like(old_params.w2)
    fisher_b2 = np.zeros_like(old_params.b2)
    for class_index in range(old_params.num_classes):
        dlogits = -probs.copy()
        dlogits[:, class_index] += 1.0
        dz1 = (dlogits @ old_params.w2) * (z1 > 0.0)
        dw1 = dz1[:, :, None] * x[:, None, :]
        dw2 = dlogits[:, :, None] * h1[:, None, :]
        class_weight = probs[:, class_index : class_index + 1]
        fisher_w1 += np.sum(class_weight[:, :, None] * dw1 * dw1, axis=0)
        fisher_b1 += np.sum(class_weight * dz1 * dz1, axis=0)
        fisher_w2 += np.sum(class_weight[:, :, None] * dw2 * dw2, axis=0)
        fisher_b2 += np.sum(class_weight * dlogits * dlogits, axis=0)

    fisher_old = ModelParams(
        w1=fisher_w1 / batch,
        b1=fisher_b1 / batch,
        w2=fisher_w2 / batch,
        b2=fisher_b2 / batch,
    )
    fisher_expanded = expand_to_total_classes(fisher_old, total_classes)
    fisher_expanded.w2 = np.zeros((total_classes, fisher_old.w2.shape[1]), dtype=np.float64)
    fisher_expanded.b2 = np.zeros(total_classes, dtype=np.float64)
    fisher_expanded.w2[: old_params.num_classes] = fisher_old.w2
    fisher_expanded.b2[: old_params.num_classes] = fisher_old.b2

    flat = flatten_params(fisher_expanded)
    positive = flat[flat > 1e-14]
    if positive.size == 0:
        summary = {
            "mean": 0.0,
            "max": 0.0,
            "median_positive": 0.0,
            "positive_ratio": 0.0,
            "temperature": float(temperature),
            "label_smoothing": float(label_smoothing),
        }
    else:
        summary = {
            "mean": float(np.mean(flat)),
            "max": float(np.max(flat)),
            "median_positive": float(np.median(positive)),
            "positive_ratio": float(positive.size / flat.size),
            "temperature": float(temperature),
            "label_smoothing": float(label_smoothing),
        }
    return fisher_expanded, summary


def ewc_penalty(
    params: ModelParams,
    anchor: ModelParams,
    fisher: ModelParams,
    regularization_strength: float,
) -> float:
    flat = flatten_params(params)
    flat_anchor = flatten_params(anchor)
    flat_fisher = flatten_params(fisher)
    displacement = flat - flat_anchor
    return float(0.5 * regularization_strength * np.sum(flat_fisher * displacement * displacement))


def ewc_gradient(
    params: ModelParams,
    anchor: ModelParams,
    fisher: ModelParams,
    regularization_strength: float,
) -> ModelParams:
    flat = flatten_params(params)
    flat_anchor = flatten_params(anchor)
    flat_fisher = flatten_params(fisher)
    flat_gradient = regularization_strength * flat_fisher * (flat - flat_anchor)
    return unflatten_params(params, flat_gradient)


def project_to_penalty_cap(
    params: ModelParams,
    anchor: ModelParams,
    fisher: ModelParams,
    regularization_strength: float,
    penalty_cap: float,
) -> tuple[ModelParams, float, bool]:
    current_penalty = ewc_penalty(params, anchor, fisher, regularization_strength)
    if current_penalty <= penalty_cap or current_penalty <= 0.0:
        return params, current_penalty, False

    flat = flatten_params(params)
    flat_anchor = flatten_params(anchor)
    flat_fisher = flatten_params(fisher)
    protected = flat_fisher > 1e-14
    scale = float(np.sqrt(max(penalty_cap, 0.0) / current_penalty))
    flat[protected] = flat_anchor[protected] + scale * (flat[protected] - flat_anchor[protected])
    projected = unflatten_params(params, flat)
    projected_penalty = ewc_penalty(projected, anchor, fisher, regularization_strength)
    return projected, projected_penalty, True


def strong_constraint_summary(
    fisher: ModelParams,
    quantile: float,
) -> dict[str, float | int]:
    flat = flatten_params(fisher)
    positive_mask = flat > 1e-14
    positive_count = int(np.sum(positive_mask))
    if positive_count == 0:
        return {
            "positive_parameter_count": 0,
            "strong_parameter_count": 0,
            "strong_parameter_ratio": 0.0,
            "fisher_threshold": 0.0,
            "quantile": float(quantile),
        }
    threshold = float(np.quantile(flat[positive_mask], float(quantile)))
    strong_mask = positive_mask & (flat >= threshold)
    strong_count = int(np.sum(strong_mask))
    return {
        "positive_parameter_count": positive_count,
        "strong_parameter_count": strong_count,
        "strong_parameter_ratio": float(strong_count / flat.size),
        "strong_parameter_ratio_of_positive": float(strong_count / positive_count),
        "fisher_threshold": threshold,
        "quantile": float(quantile),
    }
