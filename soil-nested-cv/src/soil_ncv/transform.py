"""Fold-local standardization and unsupervised feature selection.

Standardization uses scikit-learn's :class:`StandardScaler` and is always fit
on training-fold rows only. Feature selection is unsupervised: within the
candidate subset it keeps the top-k features by training-fold population
variance after standardization-equivalent ranking. Because standardized
features all have unit variance on the training fold, ranking is performed on
the *raw* training-fold variance (unit-invariant ordering after scaler means
the retained identities are the most informative directions without using any
labels or held-out information). Ties resolve deterministically by canonical
feature order.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.preprocessing import StandardScaler

from .config import CANONICAL_FEATURES


@dataclass(frozen=True)
class VarianceSelector:
    """Select top-k candidate features by raw training-fold variance."""

    selected_indices: tuple[int, ...]
    selected_names: tuple[str, ...]
    ranked_names: tuple[str, ...]
    variances: tuple[float, ...]
    max_selected: int

    @classmethod
    def fit(
        cls,
        X_train: np.ndarray,
        candidate_names: list[str],
        max_selected: int,
    ) -> "VarianceSelector":
        # Population variance (ddof=0), deterministic across folds.
        variances = np.var(X_train, axis=0, ddof=0)
        canonical_order = {
            name: index for index, name in enumerate(CANONICAL_FEATURES)
        }
        order = sorted(
            range(len(candidate_names)),
            key=lambda idx: (
                -float(variances[idx]),
                canonical_order[candidate_names[idx]],
                candidate_names[idx],
            ),
        )
        keep = min(max_selected, len(candidate_names))
        selected = tuple(int(index) for index in order[:keep])
        ranked = tuple(candidate_names[index] for index in order)
        return cls(
            selected_indices=selected,
            selected_names=tuple(candidate_names[index] for index in selected),
            ranked_names=ranked,
            variances=tuple(round(float(value), 10) for value in variances),
            max_selected=max_selected,
        )

    def transform(self, X: np.ndarray) -> np.ndarray:
        return X[:, list(self.selected_indices)]


@dataclass(frozen=True)
class FittedTransform:
    """A fresh scaler + selector fit on one training fold for one subset."""

    scaler: StandardScaler
    selector: VarianceSelector
    candidate_names: tuple[str, ...]

    def transform_train(self, X_train: np.ndarray) -> np.ndarray:
        scaled = self.scaler.transform(X_train)
        return self.selector.transform(scaled)

    def transform_validation(self, X_validation: np.ndarray) -> np.ndarray:
        scaled = self.scaler.transform(X_validation)
        return self.selector.transform(scaled)


def fit_fold_transform(
    X_train: np.ndarray,
    candidate_names: list[str],
    max_selected: int,
) -> FittedTransform:
    """Fit a brand-new scaler and selector on training-fold data only."""
    scaler = StandardScaler(copy=True, with_mean=True, with_std=True)
    scaler.fit(X_train)
    selector = VarianceSelector.fit(X_train, candidate_names, max_selected)
    return FittedTransform(
        scaler=scaler,
        selector=selector,
        candidate_names=tuple(candidate_names),
    )
