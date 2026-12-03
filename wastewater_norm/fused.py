"""Blocked Welford statistics and fused LayerNorm + online Softmax.

The fused path reads the input matrix once from global memory. A row-sized
on-chip buffer receives the quantized input blocks while Welford statistics are
built. The same buffer is then reused for the LayerNorm affine values and the
online Softmax weights. This avoids the extra global read/write pair of a
separate LayerNorm -> Softmax pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import BusinessError
from .precision import cast_to_precision, finalize_output, normalize_precision


@dataclass
class FusedResult:
    output: np.ndarray
    output_unrounded: np.ndarray
    logsumexp: np.ndarray
    mean: np.ndarray
    variance: np.ndarray
    m2: np.ndarray
    block_records: list[dict[str, Any]]
    memory_ledger: dict[str, Any]
    precision: str
    block_size: int


def _validate_matrix(matrix: np.ndarray) -> np.ndarray:
    array = np.asarray(matrix)
    if array.ndim != 2:
        raise BusinessError(
            code="E_INPUT_RANK",
            message=f"input matrix must be two-dimensional, got shape {array.shape}",
            detail={"shape": list(array.shape)},
        )
    if array.shape[0] == 0:
        raise BusinessError(
            code="E_EMPTY_BATCH",
            message="input matrix has an empty batch dimension",
            field="batch",
            detail={"shape": list(array.shape)},
        )
    if array.shape[1] == 0:
        raise BusinessError(
            code="E_EMPTY_FEATURE_DIM",
            message="input matrix has an empty feature dimension",
            field="feature",
            detail={"shape": list(array.shape)},
        )

    all_nan = np.all(np.isnan(array), axis=1)
    if np.any(all_nan):
        row = int(np.flatnonzero(all_nan)[0])
        raise BusinessError(
            code="E_ALL_NAN_ROW",
            message=f"row {row} is entirely NaN and cannot enter statistics",
            row=row,
            detail={"kind": "all_nan_row"},
        )

    nonfinite = ~np.isfinite(array)
    if np.any(nonfinite):
        row, feature = (int(value) for value in np.argwhere(nonfinite)[0])
        value = array[row, feature]
        kind = "nan" if np.isnan(value) else "inf"
        raise BusinessError(
            code="E_NONFINITE_VALUE",
            message=f"non-finite {kind} value at row {row}, feature {feature}",
            row=row,
            feature=feature,
            detail={"kind": kind, "value": repr(float(value))},
        )
    return array


def _validate_parameters(
    matrix: np.ndarray, gamma: np.ndarray, beta: np.ndarray, eps: float
) -> tuple[np.ndarray, np.ndarray]:
    features = int(matrix.shape[1])
    gamma_array = np.asarray(gamma)
    beta_array = np.asarray(beta)
    for name, values in (("gamma", gamma_array), ("beta", beta_array)):
        if values.ndim != 1 or values.shape[0] != features:
            raise BusinessError(
                code="E_PARAMETER_LENGTH",
                message=f"{name} must have length {features}, got shape {values.shape}",
                field=name,
                detail={"expected": features, "shape": list(values.shape)},
            )
        if not np.all(np.isfinite(values)):
            bad = int(np.flatnonzero(~np.isfinite(values))[0])
            raise BusinessError(
                code="E_NONFINITE_PARAMETER",
                message=f"{name} contains a non-finite value at feature {bad}",
                feature=bad,
                field=name,
            )
    if not np.isfinite(eps) or float(eps) <= 0:
        raise BusinessError(
            code="E_INVALID_EPS",
            message="eps must be a finite positive number",
            field="eps",
            detail={"value": repr(eps)},
        )
    return gamma_array, beta_array


def _validate_block_size(block_size: int, features: int) -> int:
    if isinstance(block_size, bool) or not isinstance(block_size, (int, np.integer)):
        raise BusinessError(
            code="E_INVALID_BLOCK_SIZE",
            message=f"block_size must be a positive integer, got {block_size!r}",
            field="block_size",
        )
    value = int(block_size)
    if value <= 0:
        raise BusinessError(
            code="E_INVALID_BLOCK_SIZE",
            message="block_size must be greater than zero",
            field="block_size",
            detail={"block_size": value},
        )
    if value > features:
        raise BusinessError(
            code="E_BLOCK_SIZE_EXCEEDS_FEATURES",
            message=(
                f"block_size {value} exceeds feature length {features}; "
                "reduce block_size to the row width or less"
            ),
            field="block_size",
            detail={"block_size": value, "feature_length": features},
        )
    return value


def _welford_chunk(block: np.ndarray) -> tuple[int, np.ndarray, np.ndarray]:
    """FP32 Welford statistics for one [batch, chunk] block."""

    rows = int(block.shape[0])
    n = int(block.shape[1])
    mean = np.zeros(rows, dtype=np.float32)
    m2 = np.zeros(rows, dtype=np.float32)
    count = 0
    for column in range(n):
        count += 1
        value = block[:, column]
        delta = value - mean
        mean = mean + delta / np.float32(count)
        delta_after = value - mean
        m2 = m2 + delta * delta_after
    return n, mean, m2


def _chan_merge(
    count_a: int,
    mean_a: np.ndarray,
    m2_a: np.ndarray,
    count_b: int,
    mean_b: np.ndarray,
    m2_b: np.ndarray,
) -> tuple[int, np.ndarray, np.ndarray]:
    if count_a == 0:
        return count_b, mean_b.astype(np.float32, copy=True), m2_b.astype(
            np.float32, copy=True
        )
    if count_b == 0:
        return count_a, mean_a, m2_a

    total = count_a + count_b
    delta = mean_b - mean_a
    weight_b = np.float32(count_b / total)
    mean = mean_a + delta * weight_b
    correction = delta * delta * np.float32((count_a * count_b) / total)
    m2 = m2_a + m2_b + correction
    return total, np.asarray(mean, dtype=np.float32), np.asarray(
        m2, dtype=np.float32
    )


def blocked_mean_variance(
    matrix: np.ndarray,
    block_size: int,
    precision: str = "fp32",
    *,
    return_blocks: bool = False,
) -> dict[str, Any]:
    """Compute row-wise Welford mean/variance using Chan block merges."""

    array = _validate_matrix(matrix)
    precision_name = normalize_precision(precision)
    size = _validate_block_size(block_size, int(array.shape[1]))
    quantized = cast_to_precision(array, precision_name)
    rows, features = quantized.shape

    mean = np.zeros(rows, dtype=np.float32)
    m2 = np.zeros(rows, dtype=np.float32)
    count = 0
    block_records: list[dict[str, Any]] = []

    for block_index, start in enumerate(range(0, features, size)):
        end = min(start + size, features)
        n = end - start
        block = quantized[:, start:end]
        block_count, block_mean, block_m2 = _welford_chunk(block)
        count, mean, m2 = _chan_merge(
            count, mean, m2, block_count, block_mean, block_m2
        )
        if return_blocks:
            block_records.append(
                {
                    "block_index": block_index,
                    "start": start,
                    "end": end,
                    "length": n,
                    "tail": end == features and n < size,
                    "welford_merge_count": rows,
                }
            )

    variance = m2 / np.float32(features)
    result: dict[str, Any] = {
        "mean": mean,
        "variance": variance,
        "m2": m2,
        "count": features,
        "precision": precision_name,
        "matrix": quantized,
    }
    if return_blocks:
        result["block_records"] = block_records
    return result


def _build_block_records(
    rows: int, features: int, block_size: int
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for block_index, start in enumerate(range(0, features, block_size)):
        end = min(start + block_size, features)
        n = end - start
        records.append(
            {
                "block_index": block_index,
                "start": start,
                "end": end,
                "length": n,
                "tail": end == features and n < block_size,
                "input_read_elements": rows * n,
                "output_write_elements": rows * n,
                "layernorm_parameter_read_elements": 2 * n,
                "local_cache_write_elements": rows * n,
                "local_cache_read_elements": rows * n,
                "softmax_rescale_write_elements": rows * n,
                "softmax_rescale_read_elements": rows * n,
                "welford_merge_count": rows,
            }
        )
    return records


def _memory_ledger(
    rows: int, features: int, block_size: int
) -> dict[str, Any]:
    matrix_elements = rows * features
    fused_global = 2 * matrix_elements
    two_pass_global = 4 * matrix_elements
    block_count = int(np.ceil(features / block_size))

    # The fused kernel uses one reusable on-chip row-block buffer:
    # 1 write + 1 read for statistics, 1 overwrite for affine weights,
    # 1 read + 1 write for the final rescale.
    local_read = 2 * matrix_elements
    local_write = 3 * matrix_elements

    return {
        "batch": rows,
        "features": features,
        "block_size": block_size,
        "block_count": block_count,
        "tail_block_length": features - (block_count - 1) * block_size,
        "fused": {
            "block_count": block_count,
            "tail_block_length": features - (block_count - 1) * block_size,
            "global_input_read_elements": matrix_elements,
            "global_output_write_elements": matrix_elements,
            "global_matrix_data_elements": fused_global,
            "parameter_read_elements": 2 * features,
            "local_buffer_read_elements": local_read,
            "local_buffer_write_elements": local_write,
            "input_global_traversals": 1,
        },
        "two_pass": {
            "block_count": block_count,
            "tail_block_length": features - (block_count - 1) * block_size,
            "layer_norm_read_elements": matrix_elements,
            "layer_norm_write_elements": matrix_elements,
            "softmax_read_elements": matrix_elements,
            "softmax_write_elements": matrix_elements,
            "global_matrix_data_elements": two_pass_global,
            "intermediate_tensor_elements": matrix_elements,
            "input_global_traversals": 2,
        },
        "comparison": {
            "fused_global_matrix_data_elements": fused_global,
            "two_pass_global_matrix_data_elements": two_pass_global,
            "saved_elements": two_pass_global - fused_global,
            "reduction_factor": float(two_pass_global / fused_global),
            "saved_percent": float(
                100.0 * (two_pass_global - fused_global) / two_pass_global
            ),
            "scope": (
                "matrix tensor traffic for the staged operators; excludes "
                "validation passes, precision-cast buffers, and LayerNorm "
                "parameter vectors"
            ),
        },
    }


def fused_layer_norm_softmax(
    matrix: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    block_size: int = 16,
    precision: str = "fp32",
    eps: float = 1e-5,
) -> FusedResult:
    """Fuse LayerNorm and online Softmax over one blocked input traversal."""

    precision_name = normalize_precision(precision)
    array = _validate_matrix(matrix)
    gamma_array, beta_array = _validate_parameters(array, gamma, beta, eps)
    size = _validate_block_size(block_size, int(array.shape[1]))

    quantized = cast_to_precision(array, precision_name)
    gamma_q = cast_to_precision(gamma_array, precision_name)
    beta_q = cast_to_precision(beta_array, precision_name)
    rows, features = quantized.shape
    block_records = _build_block_records(rows, features, size)

    mean = np.zeros(rows, dtype=np.float32)
    m2 = np.zeros(rows, dtype=np.float32)
    count = 0

    # LayerNorm statistics pass. The input block is read once from global
    # memory and retained in the on-chip buffer for the later affine step.
    cache = np.empty((rows, features), dtype=np.float32)
    for start in range(0, features, size):
        end = min(start + size, features)
        block = quantized[:, start:end]
        cache[:, start:end] = block
        block_count, block_mean, block_m2 = _welford_chunk(block)
        count, mean, m2 = _chan_merge(
            count, mean, m2, block_count, block_mean, block_m2
        )

    variance = m2 / np.float32(features)
    inv_std = np.float32(1.0) / np.sqrt(variance + np.float32(eps))

    running_max = np.full(rows, -np.inf, dtype=np.float32)
    running_sum = np.zeros(rows, dtype=np.float32)
    scale_factors: list[np.ndarray] = []

    # LayerNorm affine application and online Softmax over the cached blocks.
    for start in range(0, features, size):
        end = min(start + size, features)
        normalized = (
            (cache[:, start:end] - mean[:, None])
            * inv_std[:, None]
            * gamma_q[None, start:end]
            + beta_q[None, start:end]
        )
        block_max = np.max(normalized, axis=1).astype(np.float32)
        new_max = np.maximum(running_max, block_max)
        scale = np.where(
            np.isfinite(running_max),
            np.exp(running_max - new_max),
            np.float32(0.0),
        ).astype(np.float32)
        weights = np.exp(normalized - new_max[:, None]).astype(np.float32)

        # Overwrite the cached raw block with exponent weights. No extra
        # intermediate tensor is materialized.
        cache[:, start:end] = weights
        running_sum = running_sum * scale + np.sum(weights, axis=1, dtype=np.float32)
        scale_factors.append(scale)
        running_max = new_max

    # Reverse suffix products are the accumulated output rescale factors.
    suffix_scale = np.ones(rows, dtype=np.float32)
    for block_index in range(len(scale_factors) - 1, -1, -1):
        start = block_index * size
        end = min(start + size, features)
        cache[:, start:end] = (
            cache[:, start:end] * suffix_scale[:, None] / running_sum[:, None]
        )
        suffix_scale = suffix_scale * scale_factors[block_index]

    logsumexp = np.log(running_sum) + running_max
    output_unrounded = cache
    output = finalize_output(output_unrounded, precision_name)

    if not np.all(np.isfinite(output)) or not np.all(np.isfinite(logsumexp)):
        raise BusinessError(
            code="E_NONFINITE_RESULT",
            message="fused normalization produced a non-finite result",
            detail={
                "nonfinite_outputs": int(np.size(output) - np.count_nonzero(np.isfinite(output))),
                "nonfinite_logsumexp": int(
                    np.size(logsumexp) - np.count_nonzero(np.isfinite(logsumexp))
                ),
            },
        )

    return FusedResult(
        output=output,
        output_unrounded=output_unrounded,
        logsumexp=logsumexp,
        mean=mean,
        variance=variance,
        m2=m2,
        block_records=block_records,
        memory_ledger=_memory_ledger(rows, features, size),
        precision=precision_name,
        block_size=size,
    )


def _softmax_dense(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    row_max = np.max(values, axis=1)
    exponentials = np.exp(values - row_max[:, None])
    denominator = np.sum(exponentials, axis=1, dtype=np.float32)
    probabilities = exponentials / denominator[:, None]
    logsumexp = np.log(denominator) + row_max
    return probabilities.astype(np.float32), logsumexp.astype(np.float32)


def separate_two_pass(
    matrix: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    block_size: int = 16,
    precision: str = "fp32",
    eps: float = 1e-5,
) -> FusedResult:
    """Reference two-pass composition used for traffic comparison.

    This deliberately materializes the LayerNorm intermediate tensor. It is not
    the production path; it exists so the fused kernel can be compared with the
    old LayerNorm -> Softmax scheduling.
    """

    precision_name = normalize_precision(precision)
    array = _validate_matrix(matrix)
    gamma_array, beta_array = _validate_parameters(array, gamma, beta, eps)
    size = _validate_block_size(block_size, int(array.shape[1]))
    quantized = cast_to_precision(array, precision_name)
    gamma_q = cast_to_precision(gamma_array, precision_name)
    beta_q = cast_to_precision(beta_array, precision_name)

    stats = blocked_mean_variance(quantized, size, precision_name)
    mean = stats["mean"]
    variance = stats["variance"]
    m2 = stats["m2"]
    inv_std = np.float32(1.0) / np.sqrt(variance + np.float32(eps))
    normalized = (
        (quantized - mean[:, None]) * inv_std[:, None] * gamma_q[None, :]
        + beta_q[None, :]
    )
    # A real two-operator sequence stores this intermediate in target precision.
    normalized_stored = cast_to_precision(normalized, precision_name)
    probabilities, logsumexp = _softmax_dense(normalized_stored)
    output_unrounded = probabilities
    output = finalize_output(probabilities, precision_name)
    rows, features = quantized.shape

    return FusedResult(
        output=output,
        output_unrounded=output_unrounded,
        logsumexp=logsumexp,
        mean=mean,
        variance=variance,
        m2=m2,
        block_records=_build_block_records(rows, features, size),
        memory_ledger=_memory_ledger(rows, features, size),
        precision=precision_name,
        block_size=size,
    )


def memory_comparison(
    batch: int, features: int, block_size: int = 16
) -> dict[str, Any]:
    """Return the fused/two-pass global-memory accounting only."""

    if batch <= 0:
        raise BusinessError(
            code="E_EMPTY_BATCH",
            message="batch must be positive for memory accounting",
            field="batch",
        )
    _validate_block_size(block_size, features)
    return _memory_ledger(batch, features, block_size)
