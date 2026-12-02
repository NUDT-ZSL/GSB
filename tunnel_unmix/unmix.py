"""带正则强度的逆解混与位深限幅/过冲截断。"""

from __future__ import annotations
from dataclasses import dataclass

import numpy as np


@dataclass
class UnmixResult:
    corrected_float: np.ndarray   # 正则逆解结果（限幅后 float, C,H,W）
    corrected_u16: np.ndarray     # 最终交付整数矩阵
    inverse_operator: np.ndarray  # B = (M^T M + λI)^-1 M^T
    residual_operator: np.ndarray  # K = I - B M（正则带来的残余混叠）
    lambda_value: float
    strength: float
    clip_min: int
    clip_max: int
    below_zero: int
    above_max: int
    truncated_total: int
    truncated_per_channel: list[int]
    tradeoff: list[dict]


def ridge_operator(matrix: np.ndarray, strength: float) -> tuple[np.ndarray, float]:
    """构造归一化串扰矩阵 M 的岭正则逆算子 B 与实际 λ。

    λ = strength * trace(M^T M) / C，使强度在不同通道数/尺度下可比。
    """
    c_count = matrix.shape[0]
    scale = float(np.trace(matrix.T @ matrix) / c_count)
    lam = float(strength) * scale
    gram = matrix.T @ matrix + lam * np.eye(c_count)
    try:
        b_operator = np.linalg.solve(gram, matrix.T)
    except np.linalg.LinAlgError as exc:
        raise np.linalg.LinAlgError(f"正则逆求解失败: {exc}") from exc
    return b_operator, lam


def apply_unmix(scan: np.ndarray, dark: np.ndarray, gains: np.ndarray,
                matrix: np.ndarray, cfg: dict) -> UnmixResult:
    """暗场扣除 + 增益归一化 + 岭逆解混 + 位深限幅。"""
    sample_cfg = cfg["sample"]
    unmix_cfg = cfg["unmix"]
    bit_depth = int(sample_cfg["bit_depth"])
    clip_max = int(2 ** bit_depth - 1)
    clip_min = 0
    strength = float(unmix_cfg["regularization_strength"])

    dark_f = dark.astype(float)
    observed_dc = scan.astype(float) - dark_f[:, None, None]
    normalized = observed_dc / gains[:, None, None]

    b_operator, lam = ridge_operator(matrix, strength)
    corrected = np.einsum("kc,chw->khw", b_operator, normalized)

    below_per_channel = [int(np.count_nonzero(corrected[c] < 0))
                         for c in range(matrix.shape[0])]
    above_per_channel = [int(np.count_nonzero(corrected[c] > clip_max))
                         for c in range(matrix.shape[0])]
    below_zero = int(sum(below_per_channel))
    above_max = int(sum(above_per_channel))

    if unmix_cfg.get("clip_to_bit_depth", True):
        corrected_clipped = np.clip(corrected, clip_min, clip_max)
    else:
        corrected_clipped = corrected
    corrected_u16 = np.round(corrected_clipped).astype(np.uint16)

    residual_operator = np.eye(matrix.shape[0]) - b_operator @ matrix
    tradeoff = regularization_tradeoff(matrix, unmix_cfg.get("tradeoff_strengths", []))

    return UnmixResult(
        corrected_float=corrected_clipped,
        corrected_u16=corrected_u16,
        inverse_operator=b_operator,
        residual_operator=residual_operator,
        lambda_value=lam,
        strength=strength,
        clip_min=clip_min,
        clip_max=clip_max,
        below_zero=below_zero,
        above_max=above_max,
        truncated_total=below_zero + above_max,
        truncated_per_channel=[
            below_per_channel[c] + above_per_channel[c]
            for c in range(matrix.shape[0])
        ],
        tradeoff=tradeoff,
    )


def regularization_tradeoff(matrix: np.ndarray, strengths: list[float]) -> list[dict]:
    """在候选正则强度上量化取舍：

    - ``crosstalk_removal_rate``：串扰去除率，1 - 校正后非对角混叠质量 / 校正前；
    - ``noise_gain_rms``：逆算子元素 RMS，作为平坦区噪声放大的解析代理；
    - ``residual_leak_mass``：校正后残余非对角混叠的行和均值。
    """
    c_count = matrix.shape[0]
    before_leak = float(np.sum(np.abs(matrix - np.diag(np.diag(matrix)))))
    rows = []
    for strength in strengths:
        try:
            b_op, lam = ridge_operator(matrix, float(strength))
        except np.linalg.LinAlgError:
            rows.append({"strength": float(strength), "lambda": None,
                         "removal_rate": None, "noise_gain_rms": None,
                         "residual_leak_mass": None, "solve_ok": False})
            continue
        effective = b_op @ matrix
        after_leak = float(np.sum(np.abs(effective - np.diag(np.diag(effective)))))
        removal = 1.0 - after_leak / max(before_leak, 1e-12)
        noise_gain = float(np.sqrt(np.mean(b_op ** 2)))
        residual_mass = float(
            np.mean(np.sum(np.abs(np.eye(c_count) - effective), axis=1)
                    - np.abs(np.diag(np.eye(c_count) - effective))))
        rows.append({
            "strength": float(strength),
            "lambda": float(lam),
            "removal_rate": float(np.clip(removal, -1.0, 1.0)),
            "noise_gain_rms": noise_gain,
            "residual_leak_mass": residual_mass,
            "solve_ok": True,
        })
    return rows


def residual_leak_by_region(residual_operator: np.ndarray,
                            corrected: np.ndarray,
                            region_bbox: list[int],
                            hp_sigma: float) -> np.ndarray:
    """计算每个通道在某区域内的残余泄漏比例 L[c, region]。

    ``L[c] = sum_{k!=c} |K[c,k]| * s_k / s_c``，
    其中 K 为正则逆的残余混叠算子，s 为校正图高通稳健尺度。
    无量纲，表示残余串扰占该通道区域变化尺度的比例。
    """
    from .imaging import highpass

    y0, x0, y1, x1 = region_bbox
    c_count = corrected.shape[0]
    scales = np.array([
        float(highpass(corrected[k, y0:y1, x0:x1], hp_sigma).std()) + 1e-9
        for k in range(c_count)
    ])
    leak = np.zeros(c_count, dtype=float)
    for c in range(c_count):
        contamination = 0.0
        for k in range(c_count):
            if k != c:
                contamination += abs(float(residual_operator[c, k])) * scales[k]
        leak[c] = contamination / scales[c]
    return leak
