"""Distance matrices for the unified encoded feature matrix.

Default metric ``mixed_weighted`` is a weighted Euclidean-style distance
over the unified matrix: numeric z-scored columns contribute squared
differences, while stable integer-coded categorical columns contribute a
0/1 mismatch term (integer codes are ordinal labels, so raw code gaps must
not be interpreted as distances).  ``euclidean`` applies plain Euclidean
distance directly to the exported matrix and is provided for comparison.
"""

from __future__ import annotations

import numpy as np


def mixed_distance_matrix(
    matrix: np.ndarray,
    column_kinds: list[str],
    categorical_weight: float = 1.0,
    numeric_weight: float = 1.0,
    metric: str = "mixed_weighted",
) -> np.ndarray:
    """Return a symmetric ``(n, n)`` distance matrix."""
    n_rows = matrix.shape[0]
    if metric == "euclidean":
        diff = matrix[:, None, :] - matrix[None, :, :]
        squared = np.sum(diff * diff, axis=2)
        return np.sqrt(np.maximum(squared, 0.0))

    squared = np.zeros((n_rows, n_rows), dtype=np.float64)
    for j, kind in enumerate(column_kinds):
        column = matrix[:, j]
        if kind == "categorical":
            mismatch = (column[:, None] != column[None, :]).astype(np.float64)
            squared += float(categorical_weight) * mismatch
        else:
            diff = column[:, None] - column[None, :]
            squared += float(numeric_weight) * diff * diff
    return np.sqrt(np.maximum(squared, 0.0))


def deterministic_neighbor_order(dist_row: np.ndarray, k: int) -> np.ndarray:
    """Indices of the ``k`` nearest neighbors.

    Ties are broken by row position, so results are fully deterministic.
    The caller must have set the self distance to infinity.
    """
    order = np.lexsort((np.arange(dist_row.shape[0]), dist_row))
    return order[:k]
