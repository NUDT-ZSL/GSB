"""Deterministic low-dimensional clustering of NMF coefficient rows."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from .errors import InvalidClusterRangeError, InvalidMatrixError


@dataclass(frozen=True)
class ClusteringConfig:
    k_min: int = 2
    k_max: int = 6
    selected_k: int | None = None
    max_iter: int = 100
    tolerance: float = 1.0e-9
    n_init: int = 10
    random_state: int = 20261207
    normalize_coefficients: bool = True
    min_cluster_fraction: float = 0.05

    def validate(self, sample_count: int) -> None:
        if self.k_min < 1:
            raise InvalidClusterRangeError("k_min must be at least 1")
        if self.k_max < self.k_min:
            raise InvalidClusterRangeError("k_max must not be smaller than k_min")
        if self.k_max > sample_count:
            raise InvalidClusterRangeError(
                f"k_max {self.k_max} exceeds the number of artifacts {sample_count}",
                details={"k_max": self.k_max, "sample_count": sample_count},
            )
        if self.selected_k is not None and not (
            self.k_min <= self.selected_k <= self.k_max
        ):
            raise InvalidClusterRangeError(
                "selected_k must lie inside the requested cluster range",
                details={
                    "selected_k": self.selected_k,
                    "k_min": self.k_min,
                    "k_max": self.k_max,
                },
            )
        if self.n_init < 1:
            raise InvalidClusterRangeError("n_init must be at least 1")
        if not np.isfinite(self.tolerance) or self.tolerance < 0:
            raise InvalidClusterRangeError("clustering tolerance must be non-negative")
        if not 0.0 <= self.min_cluster_fraction <= 1.0:
            raise InvalidClusterRangeError(
                "min_cluster_fraction must be in [0, 1]"
            )


@dataclass
class ClusterCandidate:
    k: int
    labels: np.ndarray
    centroids: np.ndarray
    inertia: float
    silhouette: float | None
    n_singletons: int
    cluster_sizes: list[int]


@dataclass
class ClusterSolution:
    k: int
    labels: np.ndarray
    cluster_ids: list[str]
    centroids: np.ndarray
    inertia: float
    silhouette: float | None
    candidates: list[ClusterCandidate]
    selected_reason: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)

    def membership(self, artifact_ids: Sequence[str]) -> list[dict[str, Any]]:
        return [
            {
                "artifact_id": str(artifact_ids[index]),
                "cluster_index": int(self.labels[index]),
                "cluster_id": self.cluster_ids[int(self.labels[index])],
            }
            for index in range(len(artifact_ids))
        ]


def _squared_distances_to_centers(
    data: np.ndarray,
    centers: np.ndarray,
) -> np.ndarray:
    distances = (
        np.sum(data * data, axis=1)[:, None]
        + np.sum(centers * centers, axis=1)[None, :]
        - 2.0 * data @ centers.T
    )
    return np.maximum(distances, 0.0)


def _kmeans_plus_plus(
    data: np.ndarray,
    k: int,
    rng: np.random.Generator,
) -> np.ndarray:
    n = data.shape[0]
    centers = np.empty((k, data.shape[1]), dtype=float)
    first = int(rng.integers(0, n))
    centers[0] = data[first]
    closest = np.sum((data - centers[0]) ** 2, axis=1)
    for center_index in range(1, k):
        total = float(np.sum(closest))
        if total <= 0.0:
            available = np.setdiff1d(np.arange(n), np.arange(center_index))
            chosen = int(available[int(rng.integers(0, available.size))])
        else:
            chosen = int(rng.choice(n, p=closest / total))
        centers[center_index] = data[chosen]
        new_distance = np.sum((data - centers[center_index]) ** 2, axis=1)
        closest = np.minimum(closest, new_distance)
    return centers


def _assign_to_centers(
    data: np.ndarray,
    centers: np.ndarray,
) -> tuple[np.ndarray, float]:
    distances = _squared_distances_to_centers(data, centers)
    labels = np.argmin(distances, axis=1).astype(int)
    inertia = float(np.sum(distances[np.arange(data.shape[0]), labels]))
    return labels, inertia


def _run_single_kmeans(
    data: np.ndarray,
    k: int,
    rng: np.random.Generator,
    max_iter: int,
    tolerance: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    centers = _kmeans_plus_plus(data, k, rng)
    labels = np.zeros(data.shape[0], dtype=int)
    inertia = np.inf
    for _ in range(max_iter):
        labels, inertia = _assign_to_centers(data, centers)
        new_centers = centers.copy()
        for cluster_index in range(k):
            members = np.flatnonzero(labels == cluster_index)
            if members.size:
                new_centers[cluster_index] = np.mean(data[members], axis=0)
            else:
                current_distances = _squared_distances_to_centers(data, centers)
                own_distance = current_distances[np.arange(data.shape[0]), labels]
                replacement = int(np.argmax(own_distance))
                centers[cluster_index] = data[replacement]
                new_centers[cluster_index] = data[replacement]
                labels[replacement] = cluster_index
        shift = float(np.max(np.linalg.norm(new_centers - centers, axis=1)))
        centers = new_centers
        if shift <= tolerance:
            break
    labels, inertia = _assign_to_centers(data, centers)
    return labels, centers, inertia


def _canonicalize_labels(labels: np.ndarray, k: int) -> np.ndarray:
    order = sorted(
        range(k),
        key=lambda cluster_index: (
            int(np.min(np.flatnonzero(labels == cluster_index)))
            if np.any(labels == cluster_index)
            else labels.size,
            cluster_index,
        ),
    )
    mapping = {old: new for new, old in enumerate(order)}
    return np.asarray([mapping[int(label)] for label in labels], dtype=int)


def _cluster_kmeans(
    data: np.ndarray,
    k: int,
    config: ClusteringConfig,
) -> tuple[np.ndarray, np.ndarray, float]:
    best_labels: np.ndarray | None = None
    best_centers: np.ndarray | None = None
    best_inertia = np.inf
    for init_index in range(config.n_init):
        seed = config.random_state + k * 1009 + init_index * 7919
        rng = np.random.default_rng(seed)
        labels, centers, inertia = _run_single_kmeans(
            data,
            k,
            rng,
            max_iter=config.max_iter,
            tolerance=config.tolerance,
        )
        if (
            best_labels is None
            or inertia < best_inertia - 1.0e-12
            or (
                abs(inertia - best_inertia) <= 1.0e-12
                and np.array_equal(np.sort(labels), np.sort(best_labels))
                and np.min(labels) < np.min(best_labels)
            )
        ):
            best_labels = labels
            best_centers = centers
            best_inertia = float(inertia)
    if best_labels is None or best_centers is None:
        raise RuntimeError("KMeans failed to produce a solution")
    canonical = _canonicalize_labels(best_labels, k)
    canonical_centers = np.empty_like(best_centers)
    for cluster_index in range(k):
        members = np.flatnonzero(canonical == cluster_index)
        if members.size:
            canonical_centers[cluster_index] = np.mean(data[members], axis=0)
    return canonical, canonical_centers, best_inertia


def _silhouette_score(data: np.ndarray, labels: np.ndarray, k: int) -> float:
    if k <= 1 or k >= data.shape[0]:
        return 0.0
    if any(np.sum(labels == cluster_index) < 2 for cluster_index in range(k)):
        # Singleton clusters are not meaningful for the grouping objective.
        return -1.0
    delta = data[:, None, :] - data[None, :, :]
    distances = np.sqrt(np.sum(delta * delta, axis=2))
    scores = np.empty(data.shape[0], dtype=float)
    for artifact_index in range(data.shape[0]):
        own = labels == labels[artifact_index]
        own_size = int(np.sum(own))
        if own_size <= 1:
            scores[artifact_index] = 0.0
            continue
        a = float(np.sum(distances[artifact_index, own]) / (own_size - 1))
        b = np.inf
        for cluster_index in range(k):
            if cluster_index == labels[artifact_index]:
                continue
            other = labels == cluster_index
            if np.any(other):
                b = min(
                    b,
                    float(
                        np.mean(distances[artifact_index, other])
                    ),
                )
        scores[artifact_index] = (b - a) / max(a, b) if max(a, b) > 0 else 0.0
    return float(np.mean(scores))


def cluster_coefficients(
    coefficients: np.ndarray,
    artifact_ids: Sequence[str],
    config: ClusteringConfig | None = None,
) -> ClusterSolution:
    """Try all requested cluster counts and select by mean silhouette."""

    cfg = config or ClusteringConfig()
    matrix = np.asarray(coefficients, dtype=float)
    if matrix.ndim != 2:
        raise InvalidMatrixError("coefficient matrix must be two-dimensional")
    if matrix.shape[0] != len(artifact_ids):
        raise InvalidMatrixError(
            "coefficient row count does not match artifact identifiers",
            details={
                "coefficient_rows": int(matrix.shape[0]),
                "artifact_count": len(artifact_ids),
            },
        )
    if not np.all(np.isfinite(matrix)) or np.any(matrix < 0):
        raise InvalidMatrixError("coefficient matrix must be finite and non-negative")
    cfg.validate(matrix.shape[0])

    if cfg.normalize_coefficients:
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        data = matrix / np.maximum(norms, 1.0e-15)
    else:
        data = matrix

    candidates: list[ClusterCandidate] = []
    minimum_cluster_size = max(
        2,
        int(math.ceil(matrix.shape[0] * cfg.min_cluster_fraction)),
    )
    for k in range(cfg.k_min, cfg.k_max + 1):
        labels, centers, inertia = _cluster_kmeans(data, k, cfg)
        sizes = [int(np.sum(labels == cluster_index)) for cluster_index in range(k)]
        singleton_count = sum(1 for size in sizes if size < 2)
        if k == 1:
            silhouette = None
        else:
            silhouette = _silhouette_score(data, labels, k)
        candidates.append(
            ClusterCandidate(
                k=k,
                labels=labels,
                centroids=centers,
                inertia=inertia,
                silhouette=silhouette,
                n_singletons=singleton_count,
                cluster_sizes=sizes,
            )
        )

    eligible_candidates = [
        candidate
        for candidate in candidates
        if (
            candidate.k == 1
            or (
                candidate.n_singletons == 0
                and min(candidate.cluster_sizes) >= minimum_cluster_size
            )
        )
    ]
    if cfg.selected_k is not None:
        selected = next(
            candidate for candidate in candidates if candidate.k == cfg.selected_k
        )
        reason = {
            "method": "explicitly_requested_cluster_count",
            "selected_k": cfg.selected_k,
            "selection_rule": "selected_k was supplied by the operator",
        }
    else:
        pool = eligible_candidates if eligible_candidates else candidates
        selected = pool[0]
        for candidate in pool[1:]:
            candidate_score = (
                candidate.silhouette
                if candidate.silhouette is not None
                else -np.inf
            )
            selected_score = (
                selected.silhouette
                if selected.silhouette is not None
                else -np.inf
            )
            if candidate_score > selected_score + 1.0e-9:
                selected = candidate
        best_score = selected.silhouette
        runner_up = None
        other_candidates = [candidate for candidate in pool if candidate.k != selected.k]
        if other_candidates:
            runner_up = sorted(
                other_candidates,
                key=lambda candidate: (
                    -(
                        candidate.silhouette
                        if candidate.silhouette is not None
                        else -np.inf
                    ),
                    candidate.k,
                ),
            )[0]
        reason = {
            "method": "maximum_mean_silhouette",
            "selected_k": selected.k,
            "selected_silhouette": best_score,
            "runner_up_k": runner_up.k if runner_up is not None else None,
            "runner_up_silhouette": (
                runner_up.silhouette if runner_up is not None else None
            ),
            "selection_rule": (
                "choose the largest mean silhouette over the requested k range; "
                "ties are resolved in favour of the smaller k"
            ),
            "normalized_coefficient_rows": cfg.normalize_coefficients,
            "minimum_cluster_size_for_auto_selection": minimum_cluster_size,
            "eligible_k": [candidate.k for candidate in eligible_candidates],
            "ineligible_k": [
                candidate.k
                for candidate in candidates
                if candidate.k not in {item.k for item in eligible_candidates}
            ],
        }

    labels = selected.labels
    cluster_ids = [f"C{index + 1:02d}" for index in range(selected.k)]
    return ClusterSolution(
        k=selected.k,
        labels=labels,
        cluster_ids=cluster_ids,
        centroids=selected.centroids,
        inertia=selected.inertia,
        silhouette=selected.silhouette,
        candidates=candidates,
        selected_reason=reason,
        config={
            "k_min": cfg.k_min,
            "k_max": cfg.k_max,
            "selected_k": cfg.selected_k,
            "max_iter": cfg.max_iter,
            "tolerance": cfg.tolerance,
            "n_init": cfg.n_init,
            "random_state": cfg.random_state,
            "normalize_coefficients": cfg.normalize_coefficients,
            "min_cluster_fraction": cfg.min_cluster_fraction,
            "minimum_cluster_size_for_auto_selection": minimum_cluster_size,
        },
    )
