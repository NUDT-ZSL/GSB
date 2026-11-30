"""Input and precision validation.

Validation failures return a JSON-serializable dict carrying a business code
and never enter the attention computation.
"""

import numpy as np

from .config import DTYPE_MAP
from .errors import make_error


def _is_matrix(name, matrix):
    if not isinstance(matrix, np.ndarray):
        return make_error(
            "NOT_2D_ARRAY",
            f"{name} must be a NumPy ndarray, got {type(matrix).__name__}.",
        )
    if matrix.ndim != 2:
        return make_error(
            "NOT_2D_ARRAY",
            f"{name} must be a two-dimensional matrix, got shape {list(matrix.shape)}.",
            {"shape": list(matrix.shape), "ndim": int(matrix.ndim)},
        )
    if matrix.size == 0:
        return make_error(
            "EMPTY_MATRIX",
            f"{name} must contain at least one element, got shape {list(matrix.shape)}.",
            {"shape": list(matrix.shape)},
        )
    return None


def validate_inputs(query, key, value, precision_config):
    """Validate matrix shapes and the precision configuration.

    Rules:
      * Q, K, V are non-empty two-dimensional float matrices.
      * K and V share the same number of rows (the key/value sequence length).
      * Q and K share the last dimension (the head/key dimension).
      * V's last dimension may differ from the key dimension.
      * precision_config provides a supported dtype name and a positive chunk.
    """
    for name, matrix in (("query", query), ("key", key), ("value", value)):
        problem = _is_matrix(name, matrix)
        if problem is not None:
            return problem

    if not np.issubdtype(query.dtype, np.floating) or not np.issubdtype(
        key.dtype, np.floating
    ) or not np.issubdtype(value.dtype, np.floating):
        return make_error(
            "UNSUPPORTED_DTYPE",
            "Q, K and V must use floating-point dtypes.",
            {
                "query_dtype": str(query.dtype),
                "key_dtype": str(key.dtype),
                "value_dtype": str(value.dtype),
            },
        )

    q_rows, q_dim = query.shape
    k_rows, k_dim = key.shape
    v_rows, v_dim = value.shape

    if k_rows != v_rows:
        return make_error(
            "NON_MATCHING_KV_ROWS",
            "Key and value matrices must have the same number of rows.",
            {"key_rows": int(k_rows), "value_rows": int(v_rows)},
        )

    if q_dim != k_dim:
        return make_error(
            "NON_MATCHING_QK_DIM",
            "Query and key matrices must share the same last dimension.",
            {"query_dim": int(q_dim), "key_dim": int(k_dim)},
        )

    dtype_name = precision_config.get("dtype", "float64") if isinstance(
        precision_config, dict
    ) else getattr(precision_config, "dtype_name", None)
    if dtype_name not in DTYPE_MAP:
        return make_error(
            "INVALID_PRECISION",
            f"Unsupported precision '{dtype_name}'.",
            {"supported_precisions": sorted(DTYPE_MAP)},
        )

    chunk_size = precision_config.get("chunk_size", 64) if isinstance(
        precision_config, dict
    ) else getattr(precision_config, "chunk_size", 64)
    if not isinstance(chunk_size, (int, np.integer)) or int(chunk_size) <= 0:
        return make_error(
            "INVALID_CHUNK_SIZE",
            "chunk_size must be a positive integer.",
            {"chunk_size": chunk_size},
        )

    return {
        "ok": True,
        "q_rows": int(q_rows),
        "kv_rows": int(k_rows),
        "qk_dim": int(q_dim),
        "v_dim": int(v_dim),
        "dtype_name": dtype_name,
        "chunk_size": int(chunk_size),
    }
