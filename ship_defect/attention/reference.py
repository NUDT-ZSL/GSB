"""短序列全注意力参考前向与排序核对（业务要求 6）。"""

from __future__ import annotations

import numpy as np

from .chunked import dense_attention_forward, sparse_attention_forward


def reference_attention(q: np.ndarray, k: np.ndarray, v: np.ndarray):
    """最朴素的全注意力参考实现，独立于分块代码路径。"""
    scale = 1.0 / np.sqrt(q.shape[-1])
    scores = q @ np.swapaxes(k, -1, -2) * scale
    scores = scores - np.max(scores, axis=-1, keepdims=True)
    exp_s = np.exp(scores)
    weights = exp_s / exp_s.sum(axis=-1, keepdims=True)
    return weights, weights @ v


def compare_sparse_to_reference(q, k, v, block_size, window_blocks,
                                global_idx, defect_idx):
    """逐元素比较分块前向与全注意力参考，返回最大绝对误差等诊断量。"""
    ref_weights, ref_out = reference_attention(q, k, v)
    sparse_out, cache = sparse_attention_forward(
        q, k, v, block_size, window_blocks, global_idx, defect_idx
    )
    # 只在掩码连接位置比较权重；未连接位置分块结果必须为 0
    connected = cache.mask
    weight_err_connected = np.max(
        np.abs(cache.weights[:, connected] - ref_weights[:, connected])
    )
    weight_err_all = np.max(np.abs(cache.weights - ref_weights))
    output_err = np.max(np.abs(sparse_out - ref_out))
    unconnected_vals = cache.weights[:, ~connected]
    unconnected_zero = (
        float(np.max(np.abs(unconnected_vals))) if unconnected_vals.size else 0.0
    )
    return {
        "max_abs_weight_error_connected": float(weight_err_connected),
        "max_abs_weight_error_all": float(weight_err_all),
        "max_abs_output_error": float(output_err),
        "max_unconnected_weight": unconnected_zero,
        "block_pairs": cache.block_pairs,
        "mask": cache.mask,
        "sparse_weights": cache.weights,
        "ref_weights": ref_weights,
        "row_norm": cache.row_norm,
    }


def check_defect_token_ranking(weights: np.ndarray, defect_rows, normal_rows,
                               defect_cols) -> dict:
    """核对缺陷令牌行对缺陷/全局列的注意力是否高于普通描述令牌行。

    用标准基向量构造查询时，缺陷查询行在对应缺陷键上应取得显著更高的
    平均注意力权重。
    """
    defect_rows = np.asarray(defect_rows)
    normal_rows = np.asarray(normal_rows)
    defect_cols = np.asarray(defect_cols)
    defect_score = float(np.mean(weights[0][np.ix_(defect_rows, defect_cols)]))
    normal_score = float(np.mean(weights[0][np.ix_(normal_rows, defect_cols)]))
    return {
        "defect_row_attention": defect_score,
        "normal_row_attention": normal_score,
        "higher": bool(defect_score > normal_score),
        "margin": defect_score - normal_score,
    }
