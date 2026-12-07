"""被广播参数维度的贡献分解。

对每个参数的每个被广播轴，把全输出形状梯度沿该轴的各下标累加，
并记录该下标覆盖的输出位置范围，使工程师能定位某个候选得分偏差
来自哪一根前导/可扩展轴的归约。
"""

from __future__ import annotations

import numpy as np

from .broadcast import BroadcastEntry


def _output_ranges(axis: int, index: int, out_shape: tuple[int, ...]) -> list[dict]:
    """该轴固定为 index 时，其余各轴覆盖的输出坐标范围。"""
    ranges = []
    for dim, size in enumerate(out_shape):
        if dim == axis:
            ranges.append({"dim": dim, "start": index, "end": index, "size": 1})
        else:
            ranges.append({"dim": dim, "start": 0, "end": size - 1, "size": size})
    return ranges


def decompose(
    entry: BroadcastEntry,
    grad_full: np.ndarray,
) -> dict:
    """单参数的逐广播轴贡献分解。"""
    axes = list(entry.broadcast_axes)
    if entry.offset:
        axes = list(range(entry.offset)) + axes
    axes = sorted(set(axes))
    axis_reports = []
    total_mass = float(grad_full.sum())
    for axis in axes:
        other_axes = tuple(j for j in range(grad_full.ndim) if j != axis)
        per_index = (
            grad_full.sum(axis=other_axes) if other_axes else grad_full.copy()
        )
        kind = "leading_missing" if axis < entry.offset else "expandable_size1"
        index_rows = []
        for index in range(grad_full.shape[axis]):
            index_rows.append(
                {
                    "index": index,
                    "output_ranges": _output_ranges(
                        axis, index, tuple(grad_full.shape)
                    ),
                    "contribution": float(per_index[index]),
                }
            )
        axis_reports.append(
            {
                "tensor": entry.name,
                "axis": axis,
                "axis_kind": kind,
                "out_size": grad_full.shape[axis],
                "param_size_on_axis": 1,
                "axis_contribution_total": float(per_index.sum()),
                "index_rows": index_rows,
            }
        )
    return {
        "tensor": entry.name,
        "original_shape": list(entry.original_shape),
        "broadcast_axes": axes,
        "reuse_per_element": entry.reuse_per_element,
        "total_gradient_mass": total_mass,
        "axes": axis_reports,
    }
