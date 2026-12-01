"""分块稀疏注意力前向/反向与全注意力参考实现（纯 NumPy）。

连接规则（业务要求 1）：
    每个查询行只对三类键块计算注意力——
    1. 所在查询块前后 ``window_blocks`` 范围内的局部窗口键块；
    2. 包含全局令牌（global token）的键块；
    3. 包含缺陷标记令牌（defect keyword token）的键块。

前向对每条查询行采用数值稳定的在线累积（running max + 修正因子），
输出稠密注意力权重矩阵（未连接位置为 0）、逐行归一化常数与覆盖块对清单。
反向只遍历实际连接的块对，未连接块对天然零梯度。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class AttentionCache:
    mode: str
    block_size: int
    window_blocks: int
    block_pairs: list
    mask: np.ndarray
    scores: dict            # 稀疏模式：(qb, kb) -> (B, bq, bk)；全注意力：{"dense": ...}
    block_weights: dict     # 稀疏模式：(qb, kb) -> (B, bq, bk)；全注意力：{"dense": (B,L,L)}
    row_lse: np.ndarray     # (B, L) log-sum-exp
    row_norm: np.ndarray    # (B, L) exp(lse)，逐行归一化常数
    global_idx: np.ndarray
    defect_idx: np.ndarray
    q: np.ndarray = None
    k: np.ndarray = None

    @property
    def weights(self) -> np.ndarray:
        """按需实体化稠密权重矩阵（仅用于结果校验，不参与训练记账）。"""
        if self.mode == "full":
            return self.block_weights["dense"]
        seq_len = self.mask.shape[0]
        b = self.q.shape[0]
        dense = np.zeros((b, seq_len, seq_len), dtype=np.float64)
        for qb, kb in self.block_pairs:
            q_lo, q_hi = qb * self.block_size, min(
                seq_len, (qb + 1) * self.block_size)
            k_lo, k_hi = kb * self.block_size, min(
                seq_len, (kb + 1) * self.block_size)
            dense[:, q_lo:q_hi, k_lo:k_hi] = self.block_weights[(qb, kb)]
        return dense


def _block_of(index: int, block_size: int) -> int:
    return index // block_size


def build_block_pairs(
    seq_len: int,
    block_size: int,
    window_blocks: int,
    global_idx: np.ndarray,
    defect_idx: np.ndarray,
) -> tuple[list[tuple[int, int]], np.ndarray]:
    """生成覆盖到的 ``(查询块, 键块)`` 清单与稠密布尔掩码。"""
    if block_size <= 0 or window_blocks < 0:
        raise ValueError("block_size 必须为正整数，window_blocks 不能为负")
    n_blocks = int(np.ceil(seq_len / block_size))
    special_blocks = set()
    for idx in np.concatenate([np.asarray(global_idx), np.asarray(defect_idx)]):
        special_blocks.add(_block_of(int(idx), block_size))

    block_pairs: list[tuple[int, int]] = []
    mask = np.zeros((seq_len, seq_len), dtype=bool)
    for qb in range(n_blocks):
        q_lo, q_hi = qb * block_size, min(seq_len, (qb + 1) * block_size)
        local_lo = max(0, qb - window_blocks)
        local_hi = min(n_blocks, qb + window_blocks + 1)
        key_blocks = set(range(local_lo, local_hi)) | special_blocks
        for kb in sorted(key_blocks):
            k_lo, k_hi = kb * block_size, min(seq_len, (kb + 1) * block_size)
            mask[q_lo:q_hi, k_lo:k_hi] = True
            block_pairs.append((qb, kb))
    return block_pairs, mask


def _scale(head_dim: int) -> float:
    return 1.0 / np.sqrt(head_dim)


def sparse_attention_forward(
    q: np.ndarray,
    k: np.ndarray,
    v: np.ndarray,
    block_size: int,
    window_blocks: int,
    global_idx: np.ndarray,
    defect_idx: np.ndarray,
    tracker=None,
    layer: str = "attn",
) -> tuple[np.ndarray, AttentionCache]:
    """分块稀疏注意力前向（在线 softmax 累积）。"""
    b, seq_len, head_dim = q.shape
    scale = _scale(head_dim)
    block_pairs, mask = build_block_pairs(
        seq_len, block_size, window_blocks, global_idx, defect_idx
    )

    if tracker is not None:
        # 掩码不实体化：只保存块对清单（Python 元组，极小），
        # 稠密布尔矩阵仅在结果校验时按需生成，避免稀疏模式反被掩码拖垮
        tracker.reserve(f"{layer}.block_pair_list", (len(block_pairs), 2),
                        itemsize=4)

    running_max = np.full((b, seq_len), -np.inf, dtype=np.float64)
    running_denom = np.zeros((b, seq_len), dtype=np.float64)
    output = np.zeros_like(q, dtype=np.float64)
    score_store: dict = {}
    connected_weight_bytes = 0

    # ---- 第一遍：逐块对在线累积，数值稳定 ----
    for qb, kb in block_pairs:
        q_lo, q_hi = qb * block_size, min(seq_len, (qb + 1) * block_size)
        k_lo, k_hi = kb * block_size, min(seq_len, (kb + 1) * block_size)
        q_blk = q[:, q_lo:q_hi]
        k_blk = k[:, k_lo:k_hi]
        v_blk = v[:, k_lo:k_hi]
        scores = np.matmul(q_blk, np.swapaxes(k_blk, -1, -2)) * scale
        score_store[(qb, kb)] = scores
        if tracker is not None:
            tracker.note_temp(scores.shape, "forward")
            connected_weight_bytes += scores.size * scores.itemsize

        blk_max = np.max(scores, axis=-1)                                  # (B, bq)
        prev_max = running_max[:, q_lo:q_hi]
        new_max = np.maximum(prev_max, blk_max)
        correction = np.exp(prev_max - new_max)                            # 旧结果修正
        probs = np.exp(scores - new_max[..., None])                        # (B, bq, bk)
        blk_sum = probs.sum(axis=-1)

        running_denom[:, q_lo:q_hi] = (
            running_denom[:, q_lo:q_hi] * correction + blk_sum
        )
        output[:, q_lo:q_hi] = (
            output[:, q_lo:q_hi] * correction[..., None]
            + np.matmul(probs, v_blk)
        )
        running_max[:, q_lo:q_hi] = new_max

    row_lse = running_max + np.log(running_denom)
    # 直接由 log-sum-exp 还原归一化常数，避免 exp(running_max) 上溢
    row_norm = np.exp(np.clip(row_lse, -500, 500))

    # ---- 第二遍：用最终归一化常数回填块级权重（稀疏存储） ----
    block_weights: dict = {}
    for qb, kb in block_pairs:
        q_lo, q_hi = qb * block_size, min(seq_len, (qb + 1) * block_size)
        k_lo, k_hi = kb * block_size, min(seq_len, (kb + 1) * block_size)
        block_weights[(qb, kb)] = np.exp(
            score_store[(qb, kb)] - row_lse[:, q_lo:q_hi, None]
        )

    output = output / running_denom[..., None]
    if tracker is not None:
        # 稀疏模式只保留块级权重（与分数同尺寸），稠密矩阵仅用于结果核对，
        # 按“实际连接块对”记账才真实反映节省量。
        tracker.reserve(
            f"{layer}.block_weights", (connected_weight_bytes // 4,), "forward",
        )
        tracker.reserve(f"{layer}.lse", row_lse.shape, "forward")

    cache = AttentionCache(
        mode="sparse",
        block_size=block_size,
        window_blocks=window_blocks,
        block_pairs=block_pairs,
        mask=mask,
        scores=score_store,
        block_weights=block_weights,
        row_lse=row_lse,
        row_norm=row_norm,
        global_idx=np.asarray(global_idx),
        defect_idx=np.asarray(defect_idx),
        q=q,
        k=k,
    )
    return output.astype(q.dtype), cache


def dense_attention_forward(q: np.ndarray, k: np.ndarray, v: np.ndarray,
                            tracker=None, layer: str = "attn"):
    """全注意力参考前向：完整 L x L softmax。"""
    b, seq_len, head_dim = q.shape
    scale = _scale(head_dim)
    scores = np.matmul(q, np.swapaxes(k, -1, -2)) * scale
    if tracker is not None:
        tracker.reserve(f"{layer}.scores", scores.shape, "forward")
    row_max = np.max(scores, axis=-1, keepdims=True)
    exp_scores = np.exp(scores - row_max)
    row_norm = exp_scores.sum(axis=-1)
    weights = exp_scores / row_norm[..., None]
    row_lse = np.squeeze(row_max, axis=-1) + np.log(row_norm)
    output = np.matmul(weights, v)
    if tracker is not None:
        tracker.reserve(f"{layer}.weights", weights.shape, "forward")
    cache = AttentionCache(
        mode="full",
        block_size=seq_len,
        window_blocks=0,
        block_pairs=[(0, 0)],
        mask=np.ones((seq_len, seq_len), dtype=bool),
        scores={"dense": scores},
        block_weights={"dense": weights},
        row_lse=row_lse,
        row_norm=np.exp(np.clip(row_lse, -500, 500)),
        global_idx=np.array([], dtype=int),
        defect_idx=np.array([], dtype=int),
        q=q,
        k=k,
    )
    return output, cache


def attention_backward(cache: AttentionCache, v: np.ndarray, d_out: np.ndarray,
                       tracker=None, layer: str = "attn"):
    """注意力反向，返回 ``(dQ, dK, dV)``。

    稀疏模式只遍历 :attr:`AttentionCache.block_pairs` 中的连接块对，
    梯度数组初始化为零，未连接块对保证零贡献。
    """
    b, seq_len, head_dim = d_out.shape
    scale = _scale(head_dim)
    d_q = np.zeros_like(d_out)
    d_k = np.zeros_like(v)
    d_v = np.zeros_like(v)

    q = cache.q
    k = cache.k

    if cache.mode == "full":
        # 全注意力是“单块覆盖全部位置”的特例，复用同一套块级 softmax 反向。
        block_pairs = [(0, 0)]
        block_size = seq_len
    else:
        block_pairs = cache.block_pairs
        block_size = cache.block_size

    if tracker is not None:
        # 反向阶段的输出梯度与 dQ/dK/dV 持续占用
        tracker.reserve(f"{layer}.d_out", d_out.shape, "backward")
        tracker.reserve(f"{layer}.dq", d_q.shape, "backward")
        tracker.reserve(f"{layer}.dk", d_k.shape, "backward")
        tracker.reserve(f"{layer}.dv", d_v.shape, "backward")

    for qb, kb in block_pairs:
        q_lo, q_hi = qb * block_size, min(seq_len, (qb + 1) * block_size)
        k_lo, k_hi = kb * block_size, min(seq_len, (kb + 1) * block_size)
        probs = (
            cache.block_weights["dense"][:, q_lo:q_hi, k_lo:k_hi]
            if cache.mode == "full"
            else cache.block_weights[(qb, kb)]
        )
        d_out_blk = d_out[:, q_lo:q_hi]
        v_blk = v[:, k_lo:k_hi]
        q_blk = q[:, q_lo:q_hi]
        k_blk = k[:, k_lo:k_hi]

        d_v[:, k_lo:k_hi] += np.matmul(np.swapaxes(probs, -1, -2), d_out_blk)
        d_probs = np.matmul(d_out_blk, np.swapaxes(v_blk, -1, -2))
        # softmax 雅可比的修正项必须对整行（全部连接键）求和，
        # 而不是只在当前块内求和——否则跨块归一化会被破坏。
        row_dp_full = _row_dp(cache, v, d_out, q_lo, q_hi)
        row_correction = _row_correction(
            cache, qb, q_lo, q_hi, block_size, seq_len, row_dp_full
        )
        d_scores = probs * (d_probs - row_correction)
        if tracker is not None:
            tracker.note_temp(d_scores.shape, "backward")
            tracker.note_temp(d_probs.shape, "backward")
        d_q[:, q_lo:q_hi] += np.matmul(d_scores, k_blk) * scale
        d_k[:, k_lo:k_hi] = d_k[:, k_lo:k_hi] + (
            np.matmul(np.swapaxes(d_scores, -1, -2), q_blk) * scale
        )
    return d_q, d_k, d_v


def _row_correction(cache, qb, q_lo, q_hi, block_size, seq_len, row_dp_full):
    """整行 sum_k(P_qk * dP_qk)，只在实际连接的键块上累加。"""
    if cache.mode == "full":
        weights = cache.block_weights["dense"][:, q_lo:q_hi, :]
        return np.sum(weights * row_dp_full, axis=-1, keepdims=True)
    correction = np.zeros(
        (cache.q.shape[0], q_hi - q_lo, 1), dtype=np.float64
    )
    for pair_qb, kb in cache.block_pairs:
        if pair_qb != qb:
            continue
        k_lo, k_hi = kb * block_size, min(seq_len, (kb + 1) * block_size)
        probs = cache.block_weights[(qb, kb)]
        correction += np.sum(
            probs * row_dp_full[:, :, k_lo:k_hi],
            axis=-1, keepdims=True,
        )
    return correction


def _row_dp(cache: AttentionCache, v: np.ndarray, d_out: np.ndarray,
            q_lo: int, q_hi: int) -> np.ndarray:
    """整行 dP = dOut @ V^T（按查询行切片，覆盖全部键位置）。"""
    return np.matmul(d_out[:, q_lo:q_hi], np.swapaxes(v, -1, -2))
