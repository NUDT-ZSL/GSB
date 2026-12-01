from __future__ import annotations

from typing import Any

import numpy as np

from .ewc import (
    estimate_fisher,
    ewc_gradient,
    ewc_penalty,
    project_to_penalty_cap,
    strong_constraint_summary,
)
from .model import (
    AdamState,
    FeatureScaler,
    ModelParams,
    add_weighted_gradients,
    adam_step,
    distillation_loss,
    expand_to_total_classes,
    fit_scaler,
    flatten_params,
    hard_cross_entropy,
    init_params,
    params_hash,
    teacher_soft_labels,
)


def train_old_model(
    x_old_train: np.ndarray,
    y_old_train: np.ndarray,
    config: dict[str, Any],
) -> tuple[ModelParams, FeatureScaler, list[dict[str, float | int]]]:
    model_config = config["model"]
    training_config = config["old_model_training"]
    scaler = fit_scaler(x_old_train)
    x_scaled = scaler.transform(x_old_train)
    old_classes = len(set(int(label) for label in y_old_train))
    rng = np.random.default_rng(int(model_config["initialization_seed"]))
    params = init_params(
        rng,
        input_dim=x_scaled.shape[1],
        hidden_dim=int(model_config["hidden_dim"]),
        num_classes=old_classes,
    )
    optimizer_state = AdamState.zeros_like(params)
    history: list[dict[str, float | int]] = []

    for epoch in range(1, int(training_config["epochs"]) + 1):
        loss, gradients = hard_cross_entropy(params, x_scaled, y_old_train)
        grad_norm = float(np.sqrt(np.sum(flatten_params(gradients) ** 2)))
        params = adam_step(
            params,
            gradients,
            optimizer_state,
            learning_rate=float(training_config["learning_rate"]),
            clip_norm=float(training_config["gradient_clip_norm"]),
        )
        predictions = np.argmax(
            (np.maximum(x_scaled @ params.w1.T + params.b1[None, :], 0.0) @ params.w2.T) + params.b2[None, :],
            axis=1,
        )
        epoch_accuracy = float(np.mean(predictions == y_old_train))
        history.append(
            {
                "epoch": epoch,
                "hard_loss": float(loss),
                "train_accuracy": epoch_accuracy,
                "gradient_norm": grad_norm,
            }
        )
    return params, scaler, history


def finetune_hard_label_baseline(
    old_model: ModelParams,
    x_new_train_scaled: np.ndarray,
    y_new_train_global: np.ndarray,
    total_classes: int,
    config: dict[str, Any],
) -> tuple[
    ModelParams,
    list[dict[str, float | int | bool]],
    dict[str, str],
]:
    training_config = config["update_training"]
    knowledge_config = config["knowledge_keep"]
    start_params = expand_to_total_classes(old_model, total_classes)
    params = start_params.copy()
    optimizer_state = AdamState.zeros_like(params)
    history: list[dict[str, float | int | bool]] = []

    for epoch in range(1, int(training_config["epochs"]) + 1):
        raw_hard_loss, hard_gradients = hard_cross_entropy(
            params, x_new_train_scaled, y_new_train_global
        )
        hard_loss = float(knowledge_config["hard_label_weight"]) * raw_hard_loss
        grad_norm = float(np.sqrt(np.sum(flatten_params(hard_gradients) ** 2)))
        params = adam_step(
            params,
            hard_gradients,
            optimizer_state,
            learning_rate=float(training_config["learning_rate"]),
            clip_norm=float(training_config["gradient_clip_norm"]),
        )
        history.append(
            {
                "epoch": epoch,
                "distill_loss": 0.0,
                "hard_loss": hard_loss,
                "raw_distill_loss": 0.0,
                "raw_hard_loss": raw_hard_loss,
                "total_data_loss": hard_loss,
                "ewc_penalty": 0.0,
                "total_loss": hard_loss,
                "strong_parameter_ratio": 0.0,
                "ewc_projection_applied": False,
                "gradient_norm": grad_norm,
            }
        )
    metadata = {
        "start_params_hash": params_hash(start_params),
        "final_params_hash": params_hash(params),
    }
    return params, history, metadata


def update_with_distillation_ewc(
    old_model: ModelParams,
    x_old_train_scaled: np.ndarray,
    x_new_train_scaled: np.ndarray,
    y_new_train_global: np.ndarray,
    total_classes: int,
    config: dict[str, Any],
) -> tuple[ModelParams, ModelParams, list[dict[str, float | int | bool]], dict[str, Any]]:
    training_config = config["update_training"]
    knowledge_config = config["knowledge_keep"]
    ewc_config = config["ewc"]
    temperature = float(knowledge_config["distillation_temperature"])
    soft_weight = float(knowledge_config["soft_label_weight"])
    hard_weight = float(knowledge_config["hard_label_weight"])
    regularization_strength = float(ewc_config["regularization_strength"])
    penalty_decay = float(ewc_config["monotonic_penalty_decay"])

    start_params = expand_to_total_classes(old_model, total_classes)
    anchor = start_params.copy()
    params = start_params.copy()
    optimizer_state = AdamState.zeros_like(params)
    teacher_probs = teacher_soft_labels(old_model, x_old_train_scaled, temperature)
    fisher, fisher_summary = estimate_fisher(
        old_model,
        x_old_train_scaled,
        total_classes,
        temperature=float(ewc_config["fisher_temperature"]),
        label_smoothing=float(ewc_config["fisher_label_smoothing"]),
    )
    strong_summary = strong_constraint_summary(
        fisher, float(ewc_config["strong_constraint_quantile"])
    )
    history: list[dict[str, float | int | bool]] = []
    penalty_cap: float | None = None
    projection_count = 0

    for epoch in range(1, int(training_config["epochs"]) + 1):
        raw_soft_loss, soft_gradients = distillation_loss(
            params, x_old_train_scaled, teacher_probs, temperature
        )
        raw_hard_loss, hard_gradients = hard_cross_entropy(
            params, x_new_train_scaled, y_new_train_global
        )
        data_gradients = add_weighted_gradients(soft_gradients, soft_weight, hard_gradients, hard_weight)
        ewc_gradients = ewc_gradient(params, anchor, fisher, regularization_strength)
        total_gradients = add_weighted_gradients(data_gradients, 1.0, ewc_gradients, 1.0)
        grad_norm = float(np.sqrt(np.sum(flatten_params(total_gradients) ** 2)))
        params = adam_step(
            params,
            total_gradients,
            optimizer_state,
            learning_rate=float(training_config["learning_rate"]),
            clip_norm=float(training_config["gradient_clip_norm"]),
        )

        penalty = ewc_penalty(params, anchor, fisher, regularization_strength)
        projection_applied = False
        if penalty_cap is None:
            penalty_cap = penalty
        else:
            target_cap = max(0.0, penalty_cap * penalty_decay)
            params, penalty, projection_applied = project_to_penalty_cap(
                params, anchor, fisher, regularization_strength, target_cap
            )
            if projection_applied:
                projection_count += 1
            penalty_cap = penalty

        raw_soft_end, _ = distillation_loss(params, x_old_train_scaled, teacher_probs, temperature)
        raw_hard_end, _ = hard_cross_entropy(params, x_new_train_scaled, y_new_train_global)
        distill_component = soft_weight * raw_soft_end
        hard_component = hard_weight * raw_hard_end
        total_data_loss = distill_component + hard_component
        history.append(
            {
                "epoch": epoch,
                "distill_loss": distill_component,
                "hard_loss": hard_component,
                "raw_distill_loss": raw_soft_end,
                "raw_hard_loss": raw_hard_end,
                "total_data_loss": total_data_loss,
                "ewc_penalty": penalty,
                "total_loss": total_data_loss + penalty,
                "strong_parameter_ratio": float(strong_summary["strong_parameter_ratio"]),
                "ewc_projection_applied": projection_applied,
                "gradient_norm": grad_norm,
            }
        )

    metadata = {
        "start_params_hash": params_hash(start_params),
        "final_params_hash": params_hash(params),
        "distillation_temperature": temperature,
        "soft_label_weight": soft_weight,
        "hard_label_weight": hard_weight,
        "regularization_strength": regularization_strength,
        "penalty_decay": penalty_decay,
        "fisher_temperature": float(ewc_config["fisher_temperature"]),
        "fisher_label_smoothing": float(ewc_config["fisher_label_smoothing"]),
        "final_ewc_penalty": ewc_penalty(params, anchor, fisher, regularization_strength),
        "penalty_projection_count": projection_count,
        "fisher_summary": fisher_summary,
        "strong_constraint_summary": strong_summary,
    }
    return params, fisher, history, metadata
