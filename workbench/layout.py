"""Attention-head layout transforms and stride helpers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import WorkbenchConfig


@dataclass(slots=True)
class ChunkLayout:
    values: np.ndarray
    transpose_view_strides_elements: tuple[int, int, int]
    source_strides_elements: tuple[int, int, int]


def target_shape_and_permutation(config: WorkbenchConfig) -> tuple[tuple[int, ...], tuple[int, int, int]]:
    if config.target_layout == "heads_head_dim_sequence":
        return (
            (config.heads, config.head_dim, config.sequence_length),
            (1, 2, 0),
        )
    if config.target_layout == "heads_sequence_head_dim":
        return (
            (config.heads, config.sequence_length, config.head_dim),
            (1, 0, 2),
        )
    raise ValueError(f"unsupported target layout: {config.target_layout!r}")


def c_strides_elements(shape: tuple[int, ...]) -> tuple[int, ...]:
    strides = [1] * len(shape)
    for axis in range(len(shape) - 2, -1, -1):
        strides[axis] = strides[axis + 1] * shape[axis + 1]
    return tuple(int(value) for value in strides)


def chunk_to_layout(
    block_values: np.ndarray, config: WorkbenchConfig
) -> ChunkLayout:
    """Transpose one chunk and materialize the result in C order."""

    length = int(block_values.shape[0])
    source = block_values.reshape(length, config.heads, config.head_dim)
    _, permutation = target_shape_and_permutation(config)
    view = source.transpose(permutation)
    contiguous = np.ascontiguousarray(view, dtype=np.float64)
    return ChunkLayout(
        values=contiguous,
        transpose_view_strides_elements=tuple(
            int(v) // view.itemsize for v in view.strides
        ),
        source_strides_elements=tuple(
            int(v) // source.itemsize for v in source.strides
        ),
    )


def whole_to_layout_reference(
    activation_values: np.ndarray, config: WorkbenchConfig
) -> np.ndarray:
    """Independent whole-tensor attention-layout reference."""

    length = int(activation_values.shape[0])
    reshaped = activation_values.reshape(length, config.heads, config.head_dim)
    if config.target_layout == "heads_head_dim_sequence":
        transposed = np.transpose(reshaped, (1, 2, 0))
    elif config.target_layout == "heads_sequence_head_dim":
        transposed = np.transpose(reshaped, (1, 0, 2))
    else:
        raise ValueError(f"unsupported target layout: {config.target_layout!r}")
    return np.ascontiguousarray(transposed, dtype=np.float64)


def sequence_axis(config: WorkbenchConfig) -> int:
    return 2 if config.target_layout == "heads_head_dim_sequence" else 1


def target_slice(
    target: np.ndarray, config: WorkbenchConfig, start: int, end: int
) -> np.ndarray:
    if config.target_layout == "heads_head_dim_sequence":
        return target[:, :, start:end]
    return target[:, start:end, :]


def target_flat_runs(
    config: WorkbenchConfig, start: int, end: int
) -> list[dict]:
    """Describe the C-order flat-memory runs written by one chunk."""

    length = end - start
    heads = config.heads
    head_dim = config.head_dim
    sequence_length = config.sequence_length
    runs: list[dict] = []

    if config.target_layout == "heads_head_dim_sequence":
        for head in range(heads):
            for dim in range(head_dim):
                base = (head * head_dim + dim) * sequence_length
                runs.append(
                    {
                        "flat_start": base + start,
                        "flat_end_exclusive": base + end,
                        "run_length": length,
                        "head": head,
                        "head_dim_index": dim,
                    }
                )
    else:
        for head in range(heads):
            base = head * sequence_length * head_dim
            for residue in range(start, end):
                flat_start = base + residue * head_dim
                runs.append(
                    {
                        "flat_start": flat_start,
                        "flat_end_exclusive": flat_start + head_dim,
                        "run_length": head_dim,
                        "head": head,
                        "head_dim_index": None,
                    }
                )
    return runs


def target_element_count(config: WorkbenchConfig) -> int:
    return config.heads * config.head_dim * config.sequence_length
