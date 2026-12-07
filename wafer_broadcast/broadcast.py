"""逐维广播兼容判定、步幅视图与访存统计。

特征形状按位置图嵌套（如 [格点, 条带, 样本, 通道]），偏置/缩放参数只
覆盖尾部若干维，按 NumPy 右对齐规则沿前导维广播；长度为 1 的维视为
可扩展轴，视图步长记为 0（元素复用）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .errors import (
    E_BROADCAST,
    E_NEG_STRIDE,
    E_PARAM_OVERFLOW,
    BusinessError,
    make_dim_error,
)


@dataclass
class BroadcastEntry:
    name: str
    original_shape: tuple[int, ...]
    offset: int
    view_shape: tuple[int, ...]
    view_strides_bytes: tuple[int, ...]
    view_strides_elements: tuple[int, ...]
    broadcast_axes: tuple[int, ...]
    reuse_per_element: int

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "original_shape": list(self.original_shape),
            "offset": self.offset,
            "view_shape": list(self.view_shape),
            "view_strides_bytes": list(self.view_strides_bytes),
            "view_strides_elements": list(self.view_strides_elements),
            "broadcast_axes": list(self.broadcast_axes),
            "reuse_per_element": self.reuse_per_element,
        }


@dataclass
class BroadcastPlan:
    sample: str
    out_shape: tuple[int, ...]
    entries: list[BroadcastEntry] = field(default_factory=list)
    errors: list[BusinessError] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def entry(self, name: str) -> BroadcastEntry:
        for entry in self.entries:
            if entry.name == name:
                return entry
        raise KeyError(name)


def _check_param_dims(
    sample: str,
    name: str,
    feature_shape: tuple[int, ...],
    param_shape: tuple[int, ...],
) -> list[BusinessError]:
    """右对齐逐维判定，返回定位错误清单（不抛异常）。"""
    errors: list[BusinessError] = []
    offset = len(feature_shape) - len(param_shape)
    if offset < 0:
        # 参数维数比特征还多：多出的前导维按“参数长度 > 特征(视为 1)”处理。
        for d in range(-offset):
            errors.append(
                make_dim_error(
                    E_PARAM_OVERFLOW, sample, name, d, 1, param_shape[d]
                )
            )
        offset = 0
        aligned_param = param_shape[-len(feature_shape):]
    else:
        aligned_param = param_shape
    for d, param_size in enumerate(aligned_param):
        feature_size = feature_shape[offset + d]
        if param_size == feature_size or param_size == 1:
            continue
        code = E_PARAM_OVERFLOW if param_size > feature_size else E_BROADCAST
        errors.append(
            make_dim_error(
                code,
                sample,
                name,
                offset + d,
                feature_size,
                param_size,
            )
        )
    return errors


def build_plan(
    sample: str,
    feature_shape: tuple[int, ...],
    params: dict[str, np.ndarray],
) -> BroadcastPlan:
    """对所有参数做逐维兼容判定，收集全部不兼容维度。"""
    plan = BroadcastPlan(sample=sample, out_shape=tuple(feature_shape))
    for name, arr in params.items():
        plan.errors.extend(
            _check_param_dims(sample, name, feature_shape, tuple(arr.shape))
        )
    return plan


def make_broadcast_view(
    arr: np.ndarray,
    out_shape: tuple[int, ...],
    name: str,
    sample: str,
) -> tuple[np.ndarray | None, BroadcastEntry | None, list[BusinessError]]:
    """显式按步长建立广播视图，负步长单独报错。

    与 ``np.broadcast_to`` 独立计算步长：缺失前导维与长度 1 维的步长置 0。
    """
    errors: list[BusinessError] = []
    offset = len(out_shape) - arr.ndim
    if any(stride < 0 for stride in arr.strides):
        neg_dim = next(j for j, stride in enumerate(arr.strides) if stride < 0)
        errors.append(
            BusinessError(
                code=E_NEG_STRIDE,
                sample=sample,
                tensor=name,
                dim_index=offset + neg_dim,
                feature_size=None,
                param_size=None,
                message=(
                    f"样本 {sample} 的输入 {name} 存在负步长视图，禁止建立广播视图"
                ),
            )
        )

    padded_shape = (1,) * offset + tuple(arr.shape)
    strides_bytes = [0] * len(out_shape)
    broadcast_axes: list[int] = []
    for j, size in enumerate(padded_shape):
        if size == 1 and out_shape[j] != 1:
            broadcast_axes.append(j)
            strides_bytes[j] = 0
        elif size == 1:
            strides_bytes[j] = 0
        else:
            strides_bytes[j] = arr.strides[j - offset]

    if not errors and any(stride < 0 for stride in strides_bytes):
        neg_out_dim = next(j for j, s in enumerate(strides_bytes) if s < 0)
        errors.append(
            BusinessError(
                code=E_NEG_STRIDE,
                sample=sample,
                tensor=name,
                dim_index=neg_out_dim,
                feature_size=out_shape[neg_out_dim],
                param_size=1,
                message=(
                    f"样本 {sample} 的输入 {name} 广播视图第 {neg_out_dim} "
                    "维出现负步长"
                ),
            )
        )
    if errors:
        return None, None, errors

    view = np.lib.stride_tricks.as_strided(
        arr, shape=out_shape, strides=tuple(strides_bytes)
    )
    # 与 NumPy 官方广播结果对照，防止手写步长出错。
    reference = np.broadcast_to(arr, out_shape)
    if not np.array_equal(view, reference):
        raise RuntimeError(f"{name} 手写广播视图与 np.broadcast_to 结果不一致")

    itemsize = arr.dtype.itemsize
    strides_elements = tuple(s // itemsize for s in strides_bytes)
    # 复用数 = 输出元素总数 / 参数元素总数（前导缺失维已在 broadcast_axes 之外，
    # 不能再重复乘一次）。
    param_size = int(np.prod(arr.shape))
    out_size = int(np.prod(out_shape))
    reuse = out_size // param_size if param_size else out_size
    entry = BroadcastEntry(
        name=name,
        original_shape=tuple(arr.shape),
        offset=offset,
        view_shape=tuple(out_shape),
        view_strides_bytes=tuple(strides_bytes),
        view_strides_elements=tuple(strides_elements),
        broadcast_axes=tuple(broadcast_axes),
        reuse_per_element=reuse,
    )
    return view, entry, []


def reduce_to_original(
    grad_full: np.ndarray, original_shape: tuple[int, ...]
) -> tuple[np.ndarray, dict]:
    """把全输出形状的梯度回填为输入原始形状。

    先对所有需要归约的轴做显式 ``sum``（长度 1 的可扩展轴同样压缩求和，
    而不是仅 reshape），再 reshape 回原始形状。
    """
    out_shape = grad_full.shape
    offset = len(out_shape) - len(original_shape)
    padded = (1,) * offset + tuple(original_shape)
    reduce_axes = [
        j for j, size in enumerate(padded) if size == 1 and out_shape[j] != 1
    ]
    leading_axes = list(range(offset))
    all_axes = sorted(set(reduce_axes + leading_axes))
    axis_sizes = {j: out_shape[j] for j in all_axes}
    if all_axes:
        grad = grad_full.sum(axis=tuple(all_axes), keepdims=True)
    else:
        grad = grad_full
    grad = grad.reshape(original_shape)
    info = {
        "reduce_axes": list(all_axes),
        "reduce_axis_sizes": axis_sizes,
        "summed_terms": int(grad_full.size),
        "kept_elements": int(np.prod(original_shape)),
        "collapsed_elements": int(grad_full.size - np.prod(original_shape)),
    }
    return grad, info


def memory_stats(
    plan: BroadcastPlan,
    feature_names: list[str],
    feature_arrays: dict[str, np.ndarray],
    reduction_info: dict[str, dict],
) -> dict:
    """汇总逐维步长、复用计数与归约元素总数的访存统计。"""
    out_size = int(np.prod(plan.out_shape))
    entries = []
    total_collapsed = 0
    for entry in plan.entries:
        per_dim = []
        for j, out_size_j in enumerate(entry.view_shape):
            per_dim.append(
                {
                    "dim": j,
                    "out_size": out_size_j,
                    "stride_bytes": entry.view_strides_bytes[j],
                    "stride_elements": entry.view_strides_elements[j],
                    "is_broadcast": j in entry.broadcast_axes,
                }
            )
        info = reduction_info.get(entry.name, {})
        collapsed = info.get("collapsed_elements", 0)
        total_collapsed += collapsed
        entries.append(
            {
                "name": entry.name,
                "original_shape": list(entry.original_shape),
                "per_dim_strides": per_dim,
                "reuse_per_element": entry.reuse_per_element,
                "reduce_axes": info.get("reduce_axes", []),
                "reduce_axis_sizes": {
                    str(k): v for k, v in info.get("reduce_axis_sizes", {}).items()
                },
                "summed_terms": info.get("summed_terms", out_size),
                "kept_elements": info.get(
                    "kept_elements", int(np.prod(entry.original_shape))
                ),
                "collapsed_elements": collapsed,
            }
        )
    for name in feature_names:
        arr = feature_arrays[name]
        entries.append(
            {
                "name": name,
                "original_shape": list(arr.shape),
                "per_dim_strides": [
                    {
                        "dim": j,
                        "out_size": arr.shape[j],
                        "stride_bytes": arr.strides[j],
                        "stride_elements": arr.strides[j] // arr.dtype.itemsize,
                        "is_broadcast": False,
                    }
                    for j in range(arr.ndim)
                ],
                "reuse_per_element": 1,
                "reduce_axes": [],
                "reduce_axis_sizes": {},
                "summed_terms": out_size,
                "kept_elements": arr.size,
                "collapsed_elements": 0,
            }
        )
    return {
        "out_shape": list(plan.out_shape),
        "out_size": out_size,
        "entries": entries,
        "total_collapsed_elements": total_collapsed,
    }
