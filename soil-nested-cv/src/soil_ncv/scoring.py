"""Clustering fit, held-out scoring and declared degeneracy penalties.

KMeans is fit on training-fold rows and its fitted centroids assign validation
rows. The internal metric is the mean silhouette coefficient of the held-out
validation rows (range -1..1, higher is better).

Declared penalty rules (score = ``penalty_score``, default -1.0):

* ``k_too_large``: requested k exceeds the number of validation rows;
* ``empty_cluster``: at least one fitted cluster receives no validation row;
* ``singleton_cluster``: at least one validation cluster has a single member,
  which makes the silhouette coefficient undefined for that member;
* ``k_too_large_train``: k exceeds the training rows available to KMeans;
* ``all_one_cluster``: every validation row lands in the same cluster.

Penalized combinations are kept in every table with their reason; they are
never silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score


@dataclass(frozen=True)
class FitResult:
    labels: np.ndarray
    n_train_clusters: int
    random_state: int


@dataclass(frozen=True)
class ScoreResult:
    score: float
    penalized: bool
    reasons: tuple[str, ...]
    validation_labels: np.ndarray
    validation_cluster_sizes: tuple[int, ...]
    n_train_clusters: int
    metric: str = "silhouette"
    detail: dict = field(default_factory=dict)


def fit_kmeans(X_train: np.ndarray, k: int, random_state: int) -> FitResult:
    model = KMeans(
        n_clusters=k,
        init="k-means++",
        n_init=10,
        max_iter=300,
        tol=1e-4,
        random_state=random_state,
        algorithm="lloyd",
    )
    model.fit(X_train)
    return FitResult(
        labels=np.asarray(model.labels_, dtype=int),
        n_train_clusters=int(model.n_clusters),
        random_state=random_state,
    )


def _reasons_for_validation(
    validation_labels: np.ndarray, k: int, n_validation: int
) -> list[str]:
    reasons: list[str] = []
    if k > n_validation:
        reasons.append("k_too_large")
    unique, counts = np.unique(validation_labels, return_counts=True)
    if unique.size < k:
        reasons.append("empty_cluster")
    if np.any(counts == 1):
        reasons.append("singleton_cluster")
    if unique.size <= 1:
        reasons.append("all_one_cluster")
    return reasons


def score_combination(
    X_train: np.ndarray,
    X_validation: np.ndarray,
    k: int,
    penalty_score: float,
    random_state: int,
) -> ScoreResult:
    """Fit on the training fold and score the untouched validation fold."""
    n_validation = int(X_validation.shape[0])
    n_train = int(X_train.shape[0])

    if k > n_train:
        return ScoreResult(
            score=float(penalty_score),
            penalized=True,
            reasons=("k_too_large_train",),
            validation_labels=np.full(n_validation, -1, dtype=int),
            validation_cluster_sizes=(),
            n_train_clusters=0,
            detail={"n_train": n_train, "n_validation": n_validation},
        )

    model = KMeans(
        n_clusters=k,
        init="k-means++",
        n_init=10,
        max_iter=300,
        tol=1e-4,
        random_state=random_state,
        algorithm="lloyd",
    )
    model.fit(X_train)
    validation_labels = np.asarray(model.predict(X_validation), dtype=int)
    cluster_sizes = tuple(
        int(count)
        for count in np.bincount(validation_labels, minlength=k).tolist()
    )
    reasons = _reasons_for_validation(validation_labels, k, n_validation)

    if reasons:
        return ScoreResult(
            score=float(penalty_score),
            penalized=True,
            reasons=tuple(reasons),
            validation_labels=validation_labels,
            validation_cluster_sizes=cluster_sizes,
            n_train_clusters=int(model.n_clusters),
            detail={"n_train": n_train, "n_validation": n_validation},
        )

    score = float(
        silhouette_score(X_validation, validation_labels, metric="euclidean")
    )
    return ScoreResult(
        score=score,
        penalized=False,
        reasons=(),
        validation_labels=validation_labels,
        validation_cluster_sizes=cluster_sizes,
        n_train_clusters=int(model.n_clusters),
        detail={"n_train": n_train, "n_validation": n_validation},
    )
