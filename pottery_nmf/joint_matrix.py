"""Weighted column concatenation of morphology and co-occurrence blocks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class JointMatrixConfig:
    morphology_weight: float = 1.0
    cooccurrence_weight: float = 0.35
    feature_weights: dict[str, float] = field(default_factory=dict)
    cooccurrence_column_weights: dict[str, float] = field(default_factory=dict)
    normalize_columns: bool = True


@dataclass
class JointMatrix:
    matrix: np.ndarray
    morphology_columns: list[str]
    cooccurrence_columns: list[str]
    column_names: list[str]
    column_metadata: list[dict[str, Any]]


def _positive_weight(value: float, label: str) -> float:
    weight = float(value)
    if not np.isfinite(weight) or weight < 0.0:
        raise ValueError(f"{label} must be finite and non-negative")
    return weight


def build_joint_matrix(
    morphology: np.ndarray,
    cooccurrence: np.ndarray,
    morphology_features: list[str] | tuple[str, ...],
    cooccurrence_columns: list[str] | tuple[str, ...],
    config: JointMatrixConfig | None = None,
) -> JointMatrix:
    """Build the non-negative matrix used by NMF.

    Each block is optionally scaled to a unit column maximum first. The
    configured weight is then applied column-by-column. This keeps millimetre
    measurements and counts on comparable numerical scales while making every
    column's contribution explicit in the saved metadata.
    """

    cfg = config or JointMatrixConfig()
    morph = np.asarray(morphology, dtype=float)
    cooc = np.asarray(cooccurrence, dtype=float)
    if morph.ndim != 2 or cooc.ndim != 2:
        raise ValueError("morphology and cooccurrence inputs must be two-dimensional")
    if morph.shape[0] != cooc.shape[0]:
        raise ValueError("morphology and cooccurrence row counts must match")
    if morph.shape[1] != len(morphology_features):
        raise ValueError("morphology column count does not match feature names")
    if cooc.shape[1] != len(cooccurrence_columns):
        raise ValueError("cooccurrence column count does not match names")
    if not np.all(np.isfinite(morph)) or np.any(morph < 0):
        raise ValueError("morphology matrix must be finite and non-negative")
    if not np.all(np.isfinite(cooc)) or np.any(cooc < 0):
        raise ValueError("cooccurrence matrix must be finite and non-negative")

    base_morph_weight = _positive_weight(cfg.morphology_weight, "morphology_weight")
    base_cooc_weight = _positive_weight(cfg.cooccurrence_weight, "cooccurrence_weight")

    columns: list[np.ndarray] = []
    column_names: list[str] = []
    metadata: list[dict[str, Any]] = []
    for feature_index, feature in enumerate(morphology_features):
        column = morph[:, feature_index]
        scale = float(np.max(column)) if cfg.normalize_columns else 1.0
        if not np.isfinite(scale) or scale <= 0.0:
            scale = 1.0
        feature_weight = _positive_weight(
            cfg.feature_weights.get(feature, 1.0),
            f"feature_weights[{feature}]",
        )
        effective_weight = base_morph_weight * feature_weight / scale
        columns.append(column * effective_weight)
        name = f"shape_{feature}"
        column_names.append(name)
        metadata.append(
            {
                "column": name,
                "source": "morphology",
                "feature": feature,
                "raw_column_scale": scale,
                "block_weight": base_morph_weight,
                "feature_weight": feature_weight,
                "effective_weight": effective_weight,
            }
        )

    for cooc_index, column_name in enumerate(cooccurrence_columns):
        column = cooc[:, cooc_index]
        scale = float(np.max(column)) if cfg.normalize_columns else 1.0
        if not np.isfinite(scale) or scale <= 0.0:
            scale = 1.0
        column_weight = _positive_weight(
            cfg.cooccurrence_column_weights.get(column_name, 1.0),
            f"cooccurrence_column_weights[{column_name}]",
        )
        effective_weight = base_cooc_weight * column_weight / scale
        columns.append(column * effective_weight)
        name = f"strata_{column_name}"
        column_names.append(name)
        metadata.append(
            {
                "column": name,
                "source": "cooccurrence",
                "feature": column_name,
                "raw_column_scale": scale,
                "block_weight": base_cooc_weight,
                "feature_weight": column_weight,
                "effective_weight": effective_weight,
            }
        )

    matrix = np.column_stack(columns) if columns else np.empty((morph.shape[0], 0))
    if not np.all(np.isfinite(matrix)) or np.any(matrix < 0):
        raise ValueError("joint matrix construction produced invalid values")
    return JointMatrix(
        matrix=matrix,
        morphology_columns=[f"shape_{feature}" for feature in morphology_features],
        cooccurrence_columns=[f"strata_{column}" for column in cooccurrence_columns],
        column_names=column_names,
        column_metadata=metadata,
    )
