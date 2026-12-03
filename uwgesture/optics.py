"""水下光学衰减模型（生成条件）与独立参考公式（核验用）。

物理模型：经典水下成像方程
    I_c = L * a_c * T_c + B_c
    T_c = exp(-c_c * d)            颜色衰减（Beer-Lambert）
    B_c = B_inf_c * (1 - exp(-k * tau * d))   后向散射
其中衰减系数 c_c 随浑浊度 tau 线性增长，保证同一距离处
衰减强度与散射强度随浑浊度单调变化（业务要求 2）。
"""

from __future__ import annotations

import numpy as np

CHANNELS = ["R", "G", "B"]

# 清水吸收系数（红光大、蓝光小），浑浊度附加系数，散射饱和强度
_CLEAR_ATTEN = np.array([0.30, 0.12, 0.08])
_TURB_ATTEN = np.array([0.45, 0.40, 0.35])
_BACKSCATTER_INF = np.array([0.20, 0.45, 0.65])
_BACKSCATTER_RATE = 0.6


def condition_intensity(
    turbidity: np.ndarray, distance: np.ndarray, light: np.ndarray
) -> dict:
    """生成条件侧光学强度：逐帧逐通道的透过率、后向散射与观测强度。

    输入均为 (frames,) 向量，返回字典含：
      attenuation (frames, 3) 衰减透过率 T_c
      backscatter (frames, 3) 后向散射强度 B_c
      intensity   (frames, 3) 水体背景观测强度 I_c
      visibility  (frames,)   帧平均透过率
    """
    tau = np.asarray(turbidity, dtype=np.float64)[:, None]
    dist = np.asarray(distance, dtype=np.float64)[:, None]
    lum = np.asarray(light, dtype=np.float64)[:, None]

    c = _CLEAR_ATTEN + _TURB_ATTEN * tau  # (frames, 3)
    attenuation = np.exp(-c * dist)
    backscatter = _BACKSCATTER_INF * (1.0 - np.exp(-_BACKSCATTER_RATE * tau * dist))
    water_albedo = np.array([0.10, 0.30, 0.40])
    intensity = lum * water_albedo * attenuation + backscatter
    return {
        "attenuation": attenuation,
        "backscatter": backscatter,
        "intensity": np.clip(intensity, 0.0, 1.0),
        "visibility": attenuation.mean(axis=-1),
        "coefficient": c,
    }


def reference_intensity(
    turbidity: np.ndarray, distance: np.ndarray, light: np.ndarray
) -> dict:
    """独立实现的水下光学衰减参考公式（业务要求 7）。

    与 condition_intensity 使用同一组物理常数，但按
    Beer-Lambert 的对数形式与散射积分形式独立推导实现，
    用于交叉核对生成帧的颜色偏移与后向散射强度。
    """
    tau = np.asarray(turbidity, dtype=np.float64)
    dist = np.asarray(distance, dtype=np.float64)
    lum = np.asarray(light, dtype=np.float64)

    frames = tau.shape[0]
    attenuation = np.empty((frames, 3))
    backscatter = np.empty((frames, 3))
    intensity = np.empty((frames, 3))
    albedo = [0.10, 0.30, 0.40]
    for f in range(frames):
        for ch in range(3):
            # 衰减系数 = 清水项 + 浑浊项
            c = _CLEAR_ATTEN[ch] + _TURB_ATTEN[ch] * tau[f]
            # Beer-Lambert：T = 10^(-c*d / ln(10))
            attenuation[f, ch] = 10.0 ** (-c * dist[f] / np.log(10.0))
            # 后向散射沿路径积分：B = B_inf * (1 - e^(-k*tau*d))
            optical_depth = _BACKSCATTER_RATE * tau[f] * dist[f]
            backscatter[f, ch] = _BACKSCATTER_INF[ch] * (-np.expm1(-optical_depth))
            intensity[f, ch] = (
                lum[f] * albedo[ch] * attenuation[f, ch] + backscatter[f, ch]
            )
    return {
        "attenuation": attenuation,
        "backscatter": backscatter,
        "intensity": np.clip(intensity, 0.0, 1.0),
        "visibility": attenuation.mean(axis=-1),
    }


def compare_optics(condition: dict, reference: dict, rel_tol: float) -> list:
    """输出条件强度与参考强度的相对偏差超容差项（帧号、通道、两者数值）。"""
    violations = []
    for key in ("attenuation", "backscatter", "intensity"):
        cond = condition[key]
        ref = reference[key]
        for f in range(cond.shape[0]):
            for ch, name in enumerate(CHANNELS):
                c_val, r_val = cond[f, ch], ref[f, ch]
                denom = max(abs(r_val), 1e-12)
                rel = abs(c_val - r_val) / denom
                if rel > rel_tol:
                    violations.append(
                        {
                            "frame": int(f),
                            "channel": name,
                            "quantity": key,
                            "condition_value": float(c_val),
                            "reference_value": float(r_val),
                            "relative_deviation": float(rel),
                        }
                    )
    return violations
