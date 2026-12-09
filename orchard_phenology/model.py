"""小型 Elman 序列模型与确定性手写 BPTT。

仅依赖 NumPy；参数初始化、前向、反向与 SGD 更新顺序全部固定，
连续训练与检查点恢复共用同一实现，保证逐参数可比对。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import DatasetConfig

# 参数标量标识的固定扫描顺序（与 params 展平顺序一致）
PARAM_LAYOUT: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("W_x", ("F", "H")),
    ("W_h", ("H", "H")),
    ("b_h", ("H",)),
    ("W_y", ("H", "C")),
    ("b_y", ("C",)),
)


def init_parameters(cfg: DatasetConfig, seed: int) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    f_dim, h_dim, c_dim = cfg.input_dim, cfg.hidden_dim, cfg.num_classes
    # 小尺度正交/均匀初始化，避免 tanh 饱和
    wx = rng.normal(0.0, 0.1, size=(f_dim, h_dim))
    w_h = rng.normal(0.0, 0.1, size=(h_dim, h_dim))
    w_h, _ = np.linalg.qr(w_h)
    params = {
        "W_x": wx.astype(np.float64),
        "W_h": np.asarray(w_h, dtype=np.float64) * 0.1,
        "b_h": np.zeros(h_dim, dtype=np.float64),
        "W_y": rng.normal(0.0, 0.1, size=(h_dim, c_dim)).astype(np.float64),
        "b_y": np.zeros(c_dim, dtype=np.float64),
    }
    return params


def snapshot_params(params: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {key: value.copy() for key, value in params.items()}


def flatten_params(params: dict[str, np.ndarray]) -> np.ndarray:
    return np.concatenate([params[key].ravel() for key, _ in PARAM_LAYOUT])


def unflatten_params(flat: np.ndarray, cfg: DatasetConfig) -> dict[str, np.ndarray]:
    f_dim, h_dim, c_dim = cfg.input_dim, cfg.hidden_dim, cfg.num_classes
    shapes = {
        "W_x": (f_dim, h_dim),
        "W_h": (h_dim, h_dim),
        "b_h": (h_dim,),
        "W_y": (h_dim, c_dim),
        "b_y": (c_dim,),
    }
    params: dict[str, np.ndarray] = {}
    cursor = 0
    for key, _ in PARAM_LAYOUT:
        size = int(np.prod(shapes[key]))
        params[key] = flat[cursor:cursor + size].reshape(shapes[key]).copy()
        cursor += size
    return params


def scalar_param_ids(cfg: DatasetConfig) -> list[str]:
    """生成每个可训练标量的稳定标识，用于首个越界参数定位。"""
    f_dim, h_dim, c_dim = cfg.input_dim, cfg.hidden_dim, cfg.num_classes
    dims = {"F": f_dim, "H": h_dim, "C": c_dim}
    ids: list[str] = []
    for name, axes in PARAM_LAYOUT:
        shape = tuple(dims[axis] for axis in axes)
        if len(shape) == 1:
            for i in range(shape[0]):
                ids.append(f"{name}[{i}]")
        else:
            for i in range(shape[0]):
                for j in range(shape[1]):
                    ids.append(f"{name}[{i},{j}]")
    return ids


def _forward_single(
    seq: np.ndarray,
    mask: np.ndarray,
    params: dict[str, np.ndarray],
) -> tuple[np.ndarray, list[np.ndarray], np.ndarray]:
    """单条序列前向。返回 logits、逐步隐状态列表与最后有效步隐状态。"""
    h_dim = params["b_h"].shape[0]
    hidden = np.zeros(h_dim, dtype=np.float64)
    hidden_states: list[np.ndarray] = [hidden.copy()]
    for t in range(seq.shape[0]):
        if mask[t] <= 0.0:
            # 补齐段：冻结隐状态，阻断梯度
            hidden_states.append(hidden.copy())
            continue
        pre = seq[t] @ params["W_x"] + hidden @ params["W_h"] + params["b_h"]
        hidden = np.tanh(pre)
        hidden_states.append(hidden.copy())
    logits = hidden @ params["W_y"] + params["b_y"]
    return logits, hidden_states, hidden


def predict_proba(seq: np.ndarray, mask: np.ndarray,
                  params: dict[str, np.ndarray]) -> np.ndarray:
    logits, _, _ = _forward_single(seq, mask, params)
    shifted = logits - logits.max()
    exp_logits = np.exp(shifted)
    return exp_logits / exp_logits.sum()


def _zero_like(params: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {key: np.zeros_like(value) for key, value in params.items()}


def gradients_single(
    seq: np.ndarray,
    mask: np.ndarray,
    label: int,
    params: dict[str, np.ndarray],
) -> dict[str, np.ndarray]:
    """单样本交叉熵对各参数的梯度（BPTT，逐步顺序固定）。"""
    logits, hidden_states, _ = _forward_single(seq, mask, params)
    shifted = logits - logits.max()
    probs = np.exp(shifted)
    probs = probs / probs.sum()

    grad_output = probs.copy()
    grad_output[label] -= 1.0

    grads = _zero_like(params)
    last_hidden = hidden_states[-1]
    grads["W_y"] += np.outer(last_hidden, grad_output)
    grads["b_y"] += grad_output

    grad_h = params["W_y"] @ grad_output
    # BPTT：从最后一个有效时间步反向，补齐步直接跳过（梯度不回传）
    for t in range(seq.shape[0] - 1, -1, -1):
        if mask[t] <= 0.0:
            # 与前向严格对称：补齐步冻结隐状态，既不更新也不回传梯度，
            # 因此这里不能沿 W_h 把梯度传给更早的有效步。
            continue
        hidden = hidden_states[t + 1]
        prev_hidden = hidden_states[t]
        grad_pre = grad_h * (1.0 - hidden * hidden)
        grads["b_h"] += grad_pre
        grads["W_x"] += np.outer(seq[t], grad_pre)
        grads["W_h"] += np.outer(prev_hidden, grad_pre)
        # 若紧邻的更早一步是补齐步，梯度链在该冻结隐状态处终止
        if t > 0 and mask[t - 1] <= 0.0:
            grad_h = np.zeros_like(grad_h)
        else:
            grad_h = params["W_h"].T @ grad_pre
    return grads


def loss_single(seq: np.ndarray, mask: np.ndarray, label: int,
                params: dict[str, np.ndarray]) -> float:
    logits, _, _ = _forward_single(seq, mask, params)
    shifted = logits - logits.max()
    # shifted 最大值为 0，log-sum-exp 即为 log(sum(exp(shifted)))，
    # 不能再额外加一次 shifted.max()（恒为 0 以外会重复计入偏移）。
    log_sum_exp = np.log(np.exp(shifted).sum())
    return float(log_sum_exp - logits[label])


@dataclass
class WindowUpdate:
    """一个累积窗口写满（或尾批收尾）后的一次优化器更新。"""
    update_index: int
    sample_ids: list[int]
    weights: list[int]
    mean_loss: float
    grad_norm: float


def accumulate_and_step(
    params: dict[str, np.ndarray],
    window_sample_ids: list[int],
    window_weights: list[int],
    inputs: np.ndarray,
    valid_masks: np.ndarray,
    labels: np.ndarray,
    cfg: DatasetConfig,
    update_index: int,
) -> WindowUpdate:
    """对一个窗口内的有效样本出现次数做确定性加权归并并执行一次 SGD。

    归并按样本唯一标识升序：同一标识的整数次出现梯度先累加，
    再按窗口内出现总次数平均。连续与恢复路径调用方式完全一致。
    """
    if len(window_sample_ids) == 0:
        raise ValueError("空窗口不产生更新")

    paired = sorted(
        zip(window_sample_ids, window_weights),
        key=lambda item: item[0],
    )
    merged_ids: list[int] = []
    merged_weights: list[int] = []
    grad_accum = _zero_like(params)
    loss_accum = 0.0
    weight_total = 0

    for sample_id, weight in paired:
        sample_grads = gradients_single(
            inputs[sample_id], valid_masks[sample_id],
            int(labels[sample_id]), params,
        )
        for key in grad_accum:
            grad_accum[key] += sample_grads[key] * weight
        loss_accum += loss_single(
            inputs[sample_id], valid_masks[sample_id],
            int(labels[sample_id]), params,
        ) * weight
        merged_ids.append(sample_id)
        merged_weights.append(weight)
        weight_total += weight

    grad_norm_sq = 0.0
    for key in grad_accum:
        grad_accum[key] /= weight_total
        grad_norm_sq += float(np.sum(grad_accum[key] * grad_accum[key]))
    grad_norm = float(np.sqrt(grad_norm_sq))

    # 确定性 SGD（不引入随机/顺序相关项）
    for key in params:
        params[key] -= cfg.learning_rate * grad_accum[key]

    return WindowUpdate(
        update_index=update_index,
        sample_ids=merged_ids,
        weights=merged_weights,
        mean_loss=loss_accum / weight_total,
        grad_norm=grad_norm,
    )
