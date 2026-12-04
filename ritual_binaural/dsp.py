"""数字信号处理：重叠保留快速卷积、双耳 ILD/ITD 声像与诊断指标。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geometry import listener_basis
from .schema import Room


def overlap_save_convolve(
    x: np.ndarray, h: np.ndarray, block_new: int = 2048
) -> np.ndarray:
    """重叠保留法（overlap-save）线性卷积，基于 FFT 分块。

    标准 OLS：FFT 块长 N（2 的幂，且 ``N >= max(block_new, len(h))``），
    相邻输入块重叠 ``len(h)-1`` 个样本（步长 ``N-len(h)+1``）；每块环形卷积
    结果的前 ``len(h)-1`` 个样本受卷绕污染被丢弃，保留后段；并在输入前
    补 ``len(h)-1`` 个零以对齐卷积起点。返回与 ``np.convolve(x, h)`` 等长
    且逐样本一致的结果。
    """
    x = np.asarray(x, dtype=np.float64)
    h = np.asarray(h, dtype=np.float64)
    if h.size == 0:
        return np.zeros_like(x)
    if h.size == 1:
        return x * float(h[0])
    h_len = h.size
    n_fft = 1
    while n_fft < max(block_new, h_len):
        n_fft *= 2
    h_fft = np.fft.rfft(h, n=n_fft)
    stride = n_fft - h_len + 1  # 每块新贡献的正确输出样本数
    padded_x = np.concatenate([np.zeros(h_len - 1, dtype=np.float64), x])
    pieces: list[np.ndarray] = []
    start = 0
    while start < padded_x.size:
        block = np.zeros(n_fft, dtype=np.float64)
        chunk = padded_x[start:start + n_fft]
        block[: chunk.size] = chunk
        conv = np.fft.irfft(np.fft.rfft(block, n=n_fft) * h_fft, n=n_fft)
        valid = conv[h_len - 1: n_fft]  # 长度 stride
        pieces.append(valid)
        start += stride
    result = np.concatenate(pieces)
    return result[: x.size + h_len - 1]


def delay_samples(signal: np.ndarray, samples: int) -> np.ndarray:
    """把信号右移 ``samples`` 个样本（前端补零），长度增加 samples。"""
    samples = int(samples)
    if samples <= 0:
        return signal
    return np.concatenate([np.zeros(samples, dtype=signal.dtype), signal])


def ear_positions_cm(room: Room) -> tuple[np.ndarray, np.ndarray]:
    """左右耳位置（厘米）：以听音点为头中心，沿其右向量对称分布。"""
    center = np.asarray(room.listener.position_cm, dtype=np.float64)
    _, right, _ = listener_basis(room.listener.facing_deg)
    radius = float(room.listener.head_radius_cm)
    return center - radius * right, center + radius * right


def ild_gains(az_deg: float, ild_max_db: float) -> tuple[float, float, float]:
    """由方位角计算双耳电平差与左右增益。

    简化的球形头阴影模型：``ILD_R-L(dB) = ild_max * sin(az)``，
    az 为正表示声源在听音点右侧，右耳更响。增益按
    ``g_R = 10^(ILD/40)``、``g_L = 10^(-ILD/40)`` 取值（故
    ``20log10(g_R/g_L)=ILD``），再做常功率归一使 ``sqrt(g_L^2+g_R^2)=1``。
    返回 ``(g_left, g_right, ild_db_right_minus_left)``。
    """
    ild_db = ild_max_db * math.sin(math.radians(az_deg))
    g_left = 10.0 ** (-ild_db / 40.0)
    g_right = 10.0 ** (ild_db / 40.0)
    norm = math.sqrt(g_left * g_left + g_right * g_right)
    return g_left / norm, g_right / norm, ild_db


def pan_direct_stereo(
    dry: np.ndarray, az_deg: float, room: Room
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """对直达干声做双耳声像：ILD 增益 + 由耳距几何得到的 ITD 整数延迟。

    为保证延迟非负且保持左右时间差，把 ITD 整体加到较晚的一耳：
    声源在右侧时左耳延迟 ``itd_samples``、右耳不延迟。
    """
    sr = room.sample_rate
    g_left, g_right, ild_db = ild_gains(az_deg, float(room.render_config["ild_max_db"]))
    # 直达声源位置由调用方通过 az 已隐含；ITD 用 Woodworth 近似按方位计算，
    # 与镜像路径的耳距精算保持同一物理尺度（头半径）。
    a_cm = float(room.listener.head_radius_cm)
    az_rad = math.radians(az_deg)
    # Woodworth: ITD = (a/c)(theta + sin theta)，theta 为相对正中面的有向角。
    itd_s = (a_cm / 100.0) / room.c * (az_rad + math.sin(az_rad))
    itd_samples = int(round(abs(itd_s) * sr))
    if az_deg >= 0:  # 声源在右 -> 右耳近、左耳晚
        left = delay_samples(dry * g_left, itd_samples)
        right = dry * g_right
    else:
        left = dry * g_left
        right = delay_samples(dry * g_right, itd_samples)
    n = max(left.size, right.size)
    left = np.pad(left, (0, n - left.size))
    right = np.pad(right, (0, n - right.size))
    info = {
        "azimuth_deg": round(float(az_deg), 4),
        "ild_db_right_minus_left": round(ild_db, 4),
        "itd_s": round(abs(itd_s), 9),
        "itd_samples": itd_samples,
        "itd_convention": "Woodworth a/c*(theta+sin theta); 正方位=右侧=左耳晚",
        "gain_left": round(g_left, 6),
        "gain_right": round(g_right, 6),
    }
    return left, right, info


def ear_delay_indices_for_image(
    image_cm: tuple[int, int, int],
    room: Room,
    direct_length_cm: float,
) -> tuple[int, int]:
    """镜像路径在左右耳处相对“直达到达（头中心）”的整数样本下标。"""
    sr = room.sample_rate
    c_cm_s = room.c * 100.0
    ear_l, ear_r = ear_positions_cm(room)
    image = np.asarray(image_cm, dtype=np.float64)
    d_l = float(np.linalg.norm(image - ear_l))
    d_r = float(np.linalg.norm(image - ear_r))
    k_l = int(round((d_l - direct_length_cm) / c_cm_s * sr))
    k_r = int(round((d_r - direct_length_cm) / c_cm_s * sr))
    return max(0, k_l), max(0, k_r)


def energy(signal: np.ndarray) -> float:
    return float(np.sum(np.asarray(signal, dtype=np.float64) ** 2))


def rms(signal: np.ndarray) -> float:
    arr = np.asarray(signal, dtype=np.float64)
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr ** 2)))


def pearson_correlation(left: np.ndarray, right: np.ndarray) -> float:
    """左右声道皮尔逊相关度；恒定/静音时返回 0.0。"""
    l = np.asarray(left, dtype=np.float64)
    r = np.asarray(right, dtype=np.float64)
    n = min(l.size, r.size)
    if n < 2:
        return 0.0
    l = l[:n] - np.mean(l[:n])
    r = r[:n] - np.mean(r[:n])
    denom = math.sqrt(float(np.sum(l ** 2) * np.sum(r ** 2)))
    if denom < 1e-18:
        return 0.0
    return float(np.clip(np.sum(l * r) / denom, -1.0, 1.0))


def segment_energy_distribution(
    stereo: np.ndarray, sr: int, segment_count: int = 20
) -> list[dict[str, Any]]:
    """按等数量分段时窗给出能量分布（含左右 RMS）。"""
    stereo = np.asarray(stereo, dtype=np.float64)
    if stereo.ndim == 1:
        stereo = np.stack([stereo, stereo], axis=0)
    n = stereo.shape[1]
    bounds = np.linspace(0, n, segment_count + 1, dtype=int)
    segments: list[dict[str, Any]] = []
    total_e = energy(stereo)
    for i in range(segment_count):
        a, b = int(bounds[i]), int(bounds[i + 1])
        if b <= a:
            continue
        seg = stereo[:, a:b]
        e = energy(seg)
        segments.append(
            {
                "index": i,
                "start_s": round(a / sr, 4),
                "end_s": round(b / sr, 4),
                "energy": e,
                "energy_share": round(e / total_e, 6) if total_e > 0 else 0.0,
                "rms": rms(seg),
                "left_rms": rms(seg[0]),
                "right_rms": rms(seg[1]),
            }
        )
    return segments


def peak_normalize(stereo: np.ndarray, ceiling: float = 0.97) -> tuple[np.ndarray, float]:
    """峰值能量归一：仅当峰值超过 ceiling 时按比例衰减，返回 (信号, 增益)。"""
    peak = float(np.max(np.abs(stereo))) if stereo.size else 0.0
    if peak <= 1e-12:
        return stereo, 1.0
    gain = min(1.0, ceiling / peak)
    return stereo * gain, float(gain)


def soft_clip(stereo: np.ndarray, ceiling: float = 0.99) -> np.ndarray:
    """最后一道保险：tanh 软限幅，保证写 WAV 前不出现超过满幅的样本。"""
    return ceiling * np.tanh(np.asarray(stereo, dtype=np.float64) / ceiling)
