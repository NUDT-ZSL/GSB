"""Variance/MI screening and repeated-subsample stability checks."""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_selection import mutual_info_classif

from .config import Settings
from .data import normalize_label

MANDATORY_FEATURES = (
    "disagree__annotation_agreement_ratio",
    "disagree__disagreement_flag",
    "disagree__disagreement_degree",
)


def _mutual_info(X: np.ndarray, y: np.ndarray, discrete_features: Any, random_state: int) -> np.ndarray:
    # sklearn 1.9 warns when binary one-hot columns are stored as float64.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="Clustering metrics expects discrete values",
            category=UserWarning,
        )
        return mutual_info_classif(
            X,
            y,
            discrete_features=discrete_features,
            random_state=random_state,
            n_neighbors=3,
        )


@dataclass
class ScreeningResult:
    selected_features: list[str]
    selected_cross_features: list[str]
    selected_cross_combinations: list[dict[str, Any]]
    eliminated: list[dict[str, Any]]
    mutual_info: dict[str, float]
    variance: dict[str, float]
    stability: dict[str, float]
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "initial_feature_count": self.details.get("initial_feature_count", 0),
            "variance_pass_count": self.details.get("variance_pass_count", 0),
            "selected_feature_count": len(self.selected_features),
            "selected_features": self.selected_features,
            "selected_cross_features": self.selected_cross_features,
            "selected_cross_combinations": self.selected_cross_combinations,
            "eliminated_count": len(self.eliminated),
            "eliminated": self.eliminated,
            "stability": self.stability,
            "settings": self.details.get("settings", {}),
        }


def _encoded_labels(values: pd.Series | np.ndarray) -> tuple[np.ndarray, list[str]]:
    normalized = [normalize_label(value) for value in np.asarray(values, dtype=object).tolist()]
    ordered, encoded = np.unique(np.asarray(normalized, dtype=object), return_inverse=True)
    return encoded.astype(int), ordered.tolist()


def _stratified_subsample_indices(y: np.ndarray, fraction: float, rng: np.random.Generator) -> np.ndarray:
    selected: list[np.ndarray] = []
    for class_value in np.unique(y):
        class_indices = np.flatnonzero(y == class_value)
        take = max(1, int(round(len(class_indices) * fraction)))
        take = min(take, len(class_indices))
        selected.append(rng.choice(class_indices, size=take, replace=False))
    return np.sort(np.concatenate(selected))


def _top_cross_frequency(
    cross_frame: pd.DataFrame,
    y: np.ndarray,
    settings: Settings,
    cross_top_k: int,
) -> dict[str, float]:
    if cross_frame.shape[1] == 0:
        return {}
    counts = {column: 0 for column in cross_frame.columns}
    rng = np.random.default_rng(settings.seed + 1701)
    values = cross_frame.to_numpy(dtype=float)
    for repeat in range(settings.stability_repeats):
        sampled = _stratified_subsample_indices(y, settings.stability_subsample_fraction, rng)
        scores = _mutual_info(
            values[sampled],
            y[sampled],
            True,
            settings.seed + repeat + 29,
        )
        ranked = sorted(
            range(len(cross_frame.columns)),
            key=lambda index: (-float(scores[index]), cross_frame.columns[index]),
        )
        for index in ranked[: min(cross_top_k, len(ranked))]:
            counts[cross_frame.columns[index]] += 1
    return {
        column: float(count / settings.stability_repeats)
        for column, count in counts.items()
    }


def screen_features(
    matrix: pd.DataFrame,
    labels: pd.Series | np.ndarray,
    feature_kinds: dict[str, str],
    mapping: list[dict[str, Any]],
    settings: Settings,
) -> ScreeningResult:
    """Run deterministic variance, mutual-information, and stability screening."""

    if len(matrix) != len(labels):
        raise ValueError("feature matrix and labels have different row counts")
    y, class_names = _encoded_labels(np.asarray(labels, dtype=object))
    features = list(matrix.columns)
    variance = matrix.var(axis=0, ddof=0).astype(float)
    variance_pass = [
        feature for feature in features if float(variance.loc[feature]) > settings.variance_threshold
    ]
    eliminated: list[dict[str, Any]] = []
    for feature in features:
        if float(variance.loc[feature]) <= settings.variance_threshold:
            is_cross = feature_kinds.get(feature, "").startswith("cross")
            eliminated.append(
                {
                    "feature": feature,
                    "kind": feature_kinds.get(feature, "unknown"),
                    "reason": "low_variance",
                    "variance": float(variance.loc[feature]),
                    "mutual_info": None,
                    "stability": 0.0 if is_cross else None,
                }
            )

    discrete_mask = np.asarray(
        [feature_kinds.get(feature) != "numeric_quantile" for feature in variance_pass],
        dtype=bool,
    )
    mi_values = _mutual_info(
        matrix[variance_pass].to_numpy(dtype=float),
        y,
        discrete_mask,
        settings.seed,
    )
    mi_scores = {
        feature: float(score) for feature, score in zip(variance_pass, mi_values, strict=True)
    }

    cross_features = [
        feature
        for feature in variance_pass
        if feature_kinds.get(feature, "").startswith("cross")
    ]
    cross_ranked = sorted(cross_features, key=lambda feature: (-mi_scores[feature], feature))
    stability_candidates = cross_ranked[: max(20, settings.mi_top_k * 2)]
    stability = _top_cross_frequency(
        matrix[stability_candidates],
        y,
        settings,
        cross_top_k=max(2, settings.mi_top_k // 3),
    )
    for feature in cross_features:
        stability.setdefault(feature, 0.0)

    cross_budget = max(2, settings.mi_top_k // 4)
    non_cross_budget = max(1, settings.mi_top_k - cross_budget)
    non_cross_features = [
        feature
        for feature in variance_pass
        if not feature_kinds.get(feature, "").startswith("cross")
        and feature not in MANDATORY_FEATURES
    ]
    non_cross_ranked = sorted(non_cross_features, key=lambda feature: (-mi_scores[feature], feature))
    selected_non_cross = [
        feature
        for feature in non_cross_ranked
        if mi_scores[feature] >= settings.mi_threshold
    ][:non_cross_budget]
    stable_cross = [
        feature
        for feature in cross_ranked
        if mi_scores[feature] >= settings.mi_threshold
        and stability.get(feature, 0.0) >= settings.stability_threshold
    ][:cross_budget]

    mandatory = [
        feature
        for feature in MANDATORY_FEATURES
        if feature in variance_pass and feature_kinds.get(feature) == "disagreement"
    ]
    selected = mandatory + selected_non_cross + stable_cross
    selected = list(dict.fromkeys(selected))
    if not selected:
        fallback = sorted(
            variance_pass,
            key=lambda feature: (-mi_scores.get(feature, 0.0), feature),
        )[: min(settings.mi_top_k, max(1, len(variance_pass)))]
        selected = fallback

    selected_by_mi = sorted(
        selected,
        key=lambda feature: (
            feature not in MANDATORY_FEATURES,
            -mi_scores.get(feature, -1.0),
            feature,
        ),
    )
    selected_cross = [feature for feature in selected_by_mi if feature_kinds.get(feature, "").startswith("cross")]

    mapping_by_feature = {entry["encoded_feature"]: entry for entry in mapping}
    selected_cross_combinations = [
        mapping_by_feature[feature]
        for feature in selected_cross
        if feature in mapping_by_feature
    ]

    for feature in variance_pass:
        if feature in selected:
            continue
        kind = feature_kinds.get(feature, "unknown")
        is_cross = kind.startswith("cross")
        score = mi_scores.get(feature, 0.0)
        feature_stability = stability.get(feature) if is_cross else None
        if score < settings.mi_threshold:
            reason = "low_mutual_info"
        elif is_cross and feature_stability is not None and feature_stability < settings.stability_threshold:
            reason = "unstable_cross"
        elif is_cross and feature not in stability_candidates:
            reason = "not_stability_screened"
        else:
            reason = "trimmed_by_top_k_budget"
        eliminated.append(
            {
                "feature": feature,
                "kind": kind,
                "reason": reason,
                "variance": float(variance.loc[feature]),
                "mutual_info": float(score),
                "stability": float(feature_stability) if feature_stability is not None else None,
            }
        )

    eliminated = sorted(eliminated, key=lambda item: (item["reason"], item["feature"]))
    details = {
        "initial_feature_count": len(features),
        "variance_pass_count": len(variance_pass),
        "class_names": class_names,
        "settings": {
            "variance_threshold": settings.variance_threshold,
            "mi_threshold": settings.mi_threshold,
            "mi_top_k": settings.mi_top_k,
            "stability_repeats": settings.stability_repeats,
            "stability_subsample_fraction": settings.stability_subsample_fraction,
            "stability_threshold": settings.stability_threshold,
            "cross_top_k": max(2, settings.mi_top_k // 3),
        },
    }
    return ScreeningResult(
        selected_features=selected_by_mi,
        selected_cross_features=selected_cross,
        selected_cross_combinations=selected_cross_combinations,
        eliminated=eliminated,
        mutual_info=mi_scores,
        variance=variance.to_dict(),
        stability=stability,
        details=details,
    )

