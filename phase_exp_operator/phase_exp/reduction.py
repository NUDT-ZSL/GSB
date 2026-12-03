"""象限折叠 + Cody-Waite 常数小角度归约。

对每个相位 x，取 q = round(x / (PI/2))（最近的 PI/2 整数倍），
用 Cody-Waite 分段常数 M = term0 + term1 + term2 做 staged 减法:

    r = ((x - q*term0) - q*term1) - q*term2

于是 x = q*(PI/2) + r（在 float64 运算意义下），r 落在 [-PI/4, PI/4]。
quad = q mod 4 决定 sin/cos 的交换与符号因子（见 constants.QUADRANT_*）。
"""

from __future__ import annotations

import numpy as np

from .constants import (
    CW_PI_OVER_2_TERMS,
    QUADRANT_COS_SIGN,
    QUADRANT_SWAP,
    QUADRANT_SIN_SIGN,
    SMALL_ANGLE_HALF,
)
from .models import ReductionResult


def cody_waite_reduce(
    phases: np.ndarray,
    cw_terms: int = 3,
) -> ReductionResult:
    """对相位数组执行象限折叠与 Cody-Waite 归约（向量化 float64）。"""
    if cw_terms not in (1, 2, 3):
        raise ValueError(f"cw_terms 仅支持 1/2/3，收到 {cw_terms}")

    terms = CW_PI_OVER_2_TERMS[:cw_terms]
    modulus0 = np.float64(terms[0])
    x = np.asarray(phases, dtype=np.float64)

    q = np.rint(x / modulus0).astype(np.int64)

    residual = x - q * modulus0
    for term in terms[1:]:
        residual = residual - q * np.float64(term)

    quadrant = np.mod(q, 4).astype(np.int64)
    sin_sign = np.asarray(QUADRANT_SIN_SIGN, dtype=np.float64)[quadrant]
    cos_sign = np.asarray(QUADRANT_COS_SIGN, dtype=np.float64)[quadrant]
    swap = np.asarray(QUADRANT_SWAP, dtype=bool)[quadrant]

    # 归约残差即折减后的小角度相位（Cody-Waite 余数）。
    reduced_angle = residual

    return ReductionResult(
        q=q,
        quadrant=quadrant,
        reduced_angle=reduced_angle,
        cw_residual=residual,
        cw_term_count=cw_terms,
        cw_terms=terms,
        sin_sign=sin_sign,
        cos_sign=cos_sign,
        sin_from_cos=swap,
        cos_from_sin=swap,
    )


def reduction_domain_half_width() -> float:
    """小角度查表区间半宽 PI/4。"""
    return float(SMALL_ANGLE_HALF)
