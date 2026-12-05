"""场序裁定：两种顺序假设的残差能量比较、逐帧结论与置信度、行序组装。"""
from __future__ import annotations

import numpy as np

ORDER_ODD_FIRST = "odd_first"
ORDER_EVEN_FIRST = "even_first"
ORDER_CODES = {ORDER_ODD_FIRST: 0, ORDER_EVEN_FIRST: 1}
ORDER_LABELS = {0: ORDER_ODD_FIRST, 1: ORDER_EVEN_FIRST}


def decide_order(residual_odd_first: float, residual_even_first: float) -> int:
    """残差能量更小的假设获胜；严格更小才翻转，平局确定性判 odd_first。"""
    return ORDER_CODES[ORDER_ODD_FIRST] if residual_odd_first <= residual_even_first \
        else ORDER_CODES[ORDER_EVEN_FIRST]


def confidence_from_margin(r_odd: float, r_even: float, eps: float = 1e-12) -> float:
    """置信度 ∈ [0,1]：两种假设能量的相对差距，能量越悬殊置信越高。"""
    chosen = min(r_odd, r_even)
    other = max(r_odd, r_even)
    margin = (other - chosen) / (other + chosen + eps)
    return float(np.clip(margin, 0.0, 1.0))


def assemble_frame(odd_field: np.ndarray, even_field: np.ndarray,
                   order_code: int, height: int) -> np.ndarray:
    """按判定场序把两个 h×W 场交织重组为 H×W uint8 重建帧。

    order_code=0 odd_first：奇场放 0-based 偶数行；
    order_code=1 even_first：偶场放 0-based 偶数行。
    """
    width = odd_field.shape[1]
    out = np.empty((height, width), dtype=np.uint8)
    if order_code == ORDER_CODES[ORDER_ODD_FIRST]:
        out[0::2, :] = odd_field
        out[1::2, :] = even_field
    else:
        out[0::2, :] = even_field
        out[1::2, :] = odd_field
    return out


def assemble_sequence(odd: np.ndarray, even: np.ndarray,
                      decision_codes: np.ndarray) -> np.ndarray:
    """逐帧按判定码组装整段重建序列 (N,H,W) uint8。"""
    n = odd.shape[0]
    height = odd.shape[1] * 2
    width = odd.shape[2]
    out = np.empty((n, height, width), dtype=np.uint8)
    for i in range(n):
        out[i] = assemble_frame(odd[i], even[i], int(decision_codes[i]), height)
    return out
