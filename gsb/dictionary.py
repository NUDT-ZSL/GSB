"""Adaptive normal-texture dictionary and reconstruction residuals."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import ParameterError


@dataclass
class DictionaryResult:
    scores: np.ndarray
    selected_indices: np.ndarray
    selected_blocks: list[list[int]]
    rank: int
    template_distance: np.ndarray
    trim_limit: float
    rejected_blocks: int
    iterations_run: int
    singular_values: np.ndarray
    basis: np.ndarray


def _robust_limit(values: np.ndarray, mad_k: float) -> float:
    centre = float(np.median(values))
    mad = float(np.median(np.abs(values - centre)))
    spread = max(1e-9, 1.4826 * mad)
    return centre + mad_k * spread


def _basis(features: np.ndarray, selected: np.ndarray, rank: int) -> tuple[np.ndarray, np.ndarray]:
    dictionary = features[selected]
    _left, singular_values, right = np.linalg.svd(
        dictionary, full_matrices=False
    )
    numerical_rank = int(np.count_nonzero(singular_values > singular_values[0] * 1e-7))
    effective_rank = max(1, min(rank, numerical_rank, dictionary.shape[0], dictionary.shape[1]))
    return np.ascontiguousarray(right[:effective_rank].T), singular_values


def _reconstruction_scores(features: np.ndarray, basis: np.ndarray) -> np.ndarray:
    coordinates = features @ basis
    reconstructed = coordinates @ basis.T
    return np.sqrt(np.mean((features - reconstructed) ** 2, axis=1))


def build_dictionary(
    features: np.ndarray,
    config: dict[str, Any],
    grid_w: int,
) -> DictionaryResult:
    features = np.asarray(features, dtype=np.float64)
    block_count, dimension = features.shape
    requested = int(config["dictionary"]["blocks"])
    if block_count < requested:
        raise ParameterError(
            "dictionary.blocks",
            f"可用块数 {block_count} 少于字典块数 {requested}",
        )
    rank_requested = int(config["dictionary"]["rank"])
    if rank_requested > dimension:
        raise ParameterError("dictionary.rank", "字典秩大于单块特征维数")
    trim_k = float(config["dictionary"]["trim_mad_k"])
    iteration_limit = int(config["dictionary"]["iterations"])

    template = np.median(features, axis=0)
    template_distance = np.sqrt(np.mean((features - template) ** 2, axis=1))
    template_limit = _robust_limit(template_distance, trim_k)
    initial = np.flatnonzero(template_distance <= template_limit)
    if initial.size < requested:
        raise ParameterError(
            "dictionary.blocks",
            (
                f"按初始残差分布仅保留 {initial.size} 个正常纹理候选块，"
                f"少于配置的 {requested} 个"
            ),
        )
    order = np.lexsort((np.arange(initial.size), template_distance[initial]))
    selected = initial[order[:requested]]

    trim_limit = template_limit
    rejected = block_count - initial.size
    iterations_run = 0
    singular_values = np.zeros(1, dtype=np.float64)
    basis = np.zeros((dimension, 1), dtype=np.float64)
    scores = np.zeros(block_count, dtype=np.float64)

    previous_selection: np.ndarray | None = None
    for iteration in range(iteration_limit):
        iterations_run = iteration + 1
        basis, singular_values = _basis(features, selected, rank_requested)
        scores = _reconstruction_scores(features, basis)
        trim_limit = _robust_limit(scores, trim_k)
        normal_candidates = np.flatnonzero(scores <= trim_limit)
        if normal_candidates.size < requested:
            raise ParameterError(
                "dictionary.blocks",
                (
                    f"按重建残差分布仅保留 {normal_candidates.size} 个正常纹理块，"
                    f"少于配置的 {requested} 个；可检查 residual_threshold 或字典参数"
                ),
            )
        candidate_order = np.lexsort(
            (np.arange(normal_candidates.size), scores[normal_candidates])
        )
        new_selected = normal_candidates[candidate_order[:requested]]
        rejected = block_count - normal_candidates.size
        if previous_selection is not None and np.array_equal(new_selected, previous_selection):
            selected = new_selected
            break
        previous_selection = selected
        selected = new_selected

    basis, singular_values = _basis(features, selected, rank_requested)
    scores = _reconstruction_scores(features, basis)
    rows = np.divmod(selected, grid_w)
    selected_blocks = [
        [int(row), int(col)] for row, col in zip(rows[0], rows[1])
    ]
    return DictionaryResult(
        scores=scores,
        selected_indices=selected,
        selected_blocks=selected_blocks,
        rank=int(basis.shape[1]),
        template_distance=template_distance,
        trim_limit=float(trim_limit),
        rejected_blocks=int(rejected),
        iterations_run=int(iterations_run),
        singular_values=np.asarray(singular_values),
        basis=basis,
    )
