from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import Config


@dataclass(frozen=True)
class KernelSpec:
    config_id: str
    family: str
    label: str
    params: dict[str, Any]
    grid_index: int = 0


def pairwise_sq_dist(X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    x_sq = np.sum(X * X, axis=1)[:, None]
    y_sq = np.sum(Y * Y, axis=1)[None, :]
    sq = x_sq + y_sq - 2.0 * (X @ Y.T)
    return np.maximum(sq, 0.0)


def median_train_sq_distance(X_train: np.ndarray) -> float:
    sq = pairwise_sq_dist(X_train, X_train)
    n = X_train.shape[0]
    upper = sq[np.triu_indices(n, k=1)]
    return float(np.median(upper)) if upper.size else 1.0


def median_abs_dot(X_train: np.ndarray) -> float:
    gram = X_train @ X_train.T
    n = X_train.shape[0]
    upper = np.abs(gram[np.triu_indices(n, k=1)])
    value = float(np.median(upper)) if upper.size else 1.0
    return max(value, 1e-12)


def resolve_params(spec: KernelSpec, X_train: np.ndarray) -> dict[str, Any]:
    params = dict(spec.params)
    if spec.family == "rbf":
        median_sq = median_train_sq_distance(X_train)
        scale = float(params.pop("gamma_scale"))
        params["gamma"] = scale / max(median_sq, 1e-12)
        params["gamma_scale"] = scale
        params["median_sq_dist"] = median_sq
    elif spec.family == "poly":
        dot_scale = median_abs_dot(X_train)
        params["gamma"] = 1.0 / dot_scale
        params["dot_scale"] = dot_scale
    return params


def kernel_matrix(X: np.ndarray, Y: np.ndarray, family: str, params: dict[str, Any]) -> np.ndarray:
    if family == "linear":
        return X @ Y.T
    if family == "poly":
        gamma = float(params["gamma"])
        coef0 = float(params.get("coef0", 1.0))
        degree = int(params["degree"])
        base = gamma * (X @ Y.T) + coef0
        return np.power(base, degree)
    if family == "rbf":
        gamma = float(params["gamma"])
        return np.exp(-gamma * pairwise_sq_dist(X, Y))
    raise ValueError(f"未知核类型: {family}")


def build_grid(cfg: Config) -> list[KernelSpec]:
    specs: list[KernelSpec] = [
        KernelSpec(config_id="linear:default", family="linear", label="线性核", params={}),
    ]
    for degree in cfg.poly_degrees:
        specs.append(
            KernelSpec(
                config_id=f"poly:d{degree}",
                family="poly",
                label=f"多项式核(degree={degree}, coef0={cfg.poly_coef0})",
                params={"degree": int(degree), "coef0": float(cfg.poly_coef0)},
            )
        )
    for scale in cfg.rbf_gamma_scales:
        specs.append(
            KernelSpec(
                config_id=f"rbf:g{scale:g}",
                family="rbf",
                label=f"RBF核(gamma尺度={scale:g}×1/中位平方距离)",
                params={"gamma_scale": float(scale)},
            )
        )
    return specs


def family_of(config_id: str) -> str:
    return config_id.split(":", 1)[0]


def weighted_vote(
    labels: np.ndarray, weights: np.ndarray
) -> tuple[str, dict[str, int], dict[str, float]]:
    counts: dict[str, int] = {}
    scores: dict[str, float] = {}
    for label, weight in zip(labels, weights):
        key = str(label)
        counts[key] = counts.get(key, 0) + 1
        scores[key] = scores.get(key, 0.0) + float(weight)
    winner = max(scores, key=lambda lab: (scores[lab], counts[lab], lab))
    return winner, counts, scores


@dataclass
class NeighborResult:
    query_position: int
    neighbor_positions: np.ndarray
    similarities: np.ndarray
    neighbor_action: np.ndarray
    neighbor_grade: np.ndarray
    pred_action: str
    pred_grade: str
    action_votes: dict[str, int]
    grade_votes: dict[str, int]
    action_weighted: dict[str, float]
    grade_weighted: dict[str, float]


def kernel_knn_predict(
    K_val_train: np.ndarray,
    train_actions: np.ndarray,
    train_grades: np.ndarray,
    k: int,
) -> list[NeighborResult]:
    n_val = K_val_train.shape[0]
    k_eff = min(k, K_val_train.shape[1])
    results: list[NeighborResult] = []
    for q in range(n_val):
        sims = K_val_train[q]
        order = np.argsort(-sims, kind="stable")[:k_eff]
        top_sims = sims[order]
        top_actions = train_actions[order]
        top_grades = train_grades[order]
        pred_action, action_counts, action_weighted = weighted_vote(top_actions, top_sims)
        pred_grade, grade_counts, grade_weighted = weighted_vote(top_grades, top_sims)
        results.append(
            NeighborResult(
                query_position=q,
                neighbor_positions=order,
                similarities=top_sims,
                neighbor_action=top_actions,
                neighbor_grade=top_grades,
                pred_action=pred_action,
                pred_grade=pred_grade,
                action_votes=action_counts,
                grade_votes=grade_counts,
                action_weighted=action_weighted,
                grade_weighted=grade_weighted,
            )
        )
    return results
