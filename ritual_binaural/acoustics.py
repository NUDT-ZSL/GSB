"""Sabine 混响时间与确定性指数衰减随机尾音合成。"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import OCTAVE_BANDS_HZ
from .schema import SURFACE_KEYS, Room

# 倍频程带的理论上下边频（Hz），用于尾音的分频段成形。
_BAND_EDGES_HZ = {
    125: (88.4, 176.8),
    250: (176.8, 353.6),
    500: (353.6, 707.1),
    1000: (707.1, 1414.2),
    2000: (1414.2, 2828.4),
    4000: (2828.4, 5656.9),
}


@dataclass(frozen=True)
class RTReport:
    rt60_bands: dict[str, float]
    absorption_area_bands: dict[str, float]
    surface_areas_m2: dict[str, float]
    volume_m3: float
    rt_mean_s: float
    rt_max_s: float
    sabine_constant: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "formula": "RT60_b = 0.161 * V / A_b, A_b = sum(S_face * alpha_face,b)",
            "sabine_constant": round(self.sabine_constant, 5),
            "volume_m3": round(self.volume_m3, 3),
            "surface_areas_m2": {k: round(v, 3) for k, v in self.surface_areas_m2.items()},
            "absorption_area_m2_per_band": {k: round(v, 4) for k, v in self.absorption_area_bands.items()},
            "rt60_s_per_band": {k: round(v, 4) for k, v in self.rt60_bands.items()},
            "rt_mean_s": round(self.rt_mean_s, 4),
            "rt_max_s": round(self.rt_max_s, 4),
        }


def sabine_rt60(room: Room) -> RTReport:
    """按各面面积与各频段吸声系数计算 Sabine RT60。"""
    lx, ly, lz = room.dims_cm
    volume_m3 = (lx * ly * lz) / 1e6
    # 每个面的面积（m^2）：x 面由 Ly*Lz，依此类推。
    areas_cm2 = {
        "x_minus": ly * lz,
        "x_plus": ly * lz,
        "y_minus": lx * lz,
        "y_plus": lx * lz,
        "z_minus": lx * ly,
        "z_plus": lx * ly,
    }
    surface_areas_m2 = {k: v / 1e4 for k, v in areas_cm2.items()}
    sabine_constant = 24.0 * np.log(10.0) / room.c  # 约 0.161（c=343）

    absorption_area: dict[str, float] = {}
    rt: dict[str, float] = {}
    for band in OCTAVE_BANDS_HZ:
        key = str(band)
        total_a = 0.0
        for surface_key in SURFACE_KEYS:
            material_id = room.surfaces[surface_key].material_id
            alpha = room.materials[material_id].absorption[key]
            total_a += surface_areas_m2[surface_key] * alpha
        absorption_area[key] = total_a
        if total_a <= 1e-9:
            rt[key] = float(room.render_config["tail_max_seconds"])
        else:
            rt[key] = sabine_constant * volume_m3 / total_a
    rt_values = np.asarray(list(rt.values()), dtype=np.float64)
    return RTReport(
        rt60_bands=rt,
        absorption_area_bands=absorption_area,
        surface_areas_m2=surface_areas_m2,
        volume_m3=volume_m3,
        rt_mean_s=float(np.mean(rt_values)),
        rt_max_s=float(np.max(rt_values)),
        sabine_constant=sabine_constant,
    )


def source_tail_seed(room_seed: int, source_id: str, ear: int) -> int:
    """同一房间参数 + 声源 + 耳别 -> 稳定整数种子（跨进程可复现）。"""
    crc = zlib.crc32(source_id.encode("utf-8")) & 0xFFFFFFFF
    return (int(room_seed) ^ (crc * 2654435761) ^ (ear * 0x9E3779B9)) & 0x7FFFFFFF


def synthesize_tail_stereo(
    room: Room,
    source_id: str,
    rt: RTReport,
    early_offset_samples: int,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """生成双耳指数衰减随机尾音（共享基底 + 独立扩散分量）。

    每个倍频程带使用各自 Sabine RT60 构造幅度衰减
    ``exp(-ln(1000)*t/RT_b)``；尾音由一条共享随机基底与左右独立扩散分量
    按 ``h_L = h_base + k*h_diffL``、``h_R = h_base + k*h_diffR`` 混合，
    兼顾扩散去相关与自然的双耳相关度。所有种子由房间固定种子 + 声源 id
    派生，同房间参数下逐样本可复现；前 ``early_offset_samples`` 个样本为
    零，使尾音起始点恰好等于早期反射窗截断时刻。
    """
    sr = room.sample_rate
    cfg = room.render_config
    decay_db = float(cfg["tail_decay_db"])
    decay_factor = np.log(10.0 ** (decay_db / 20.0))  # 幅度衰减到 -decay_db 的 ln 系数
    tail_len_s = float(np.clip(rt.rt_max_s + 0.25, float(cfg["tail_min_seconds"]),
                               float(cfg["tail_max_seconds"])))
    tail_n = int(math.ceil(tail_len_s * sr))
    total_n = early_offset_samples + tail_n
    t = np.arange(tail_n, dtype=np.float64) / sr
    freqs = np.fft.rfftfreq(tail_n, d=1.0 / sr)
    target_onset_rms = float(cfg.get("tail_onset_rms", 0.03))
    diffuse_blend = float(cfg.get("tail_diffuse_blend", 0.6))

    def _build_ir(seed: int) -> np.ndarray:
        rng = np.random.default_rng(seed)
        white = rng.standard_normal(tail_n)
        spectrum = np.fft.rfft(white)
        tail = np.zeros(tail_n, dtype=np.float64)
        for band in OCTAVE_BANDS_HZ:
            key = str(band)
            lo, hi = _BAND_EDGES_HZ[band]
            mask = ((freqs >= lo) & (freqs <= min(hi, sr / 2.0))).astype(np.float64)
            # 边缘轻微平滑，避免砖墙壁滤波的振铃。
            if mask.sum() > 4:
                kernel = np.ones(3) / 3.0
                mask = np.convolve(mask, kernel, mode="same")
            band_time = np.fft.irfft(spectrum * mask, n=tail_n)
            rt_b = max(rt.rt60_bands[key], 0.05)
            envelope = np.exp(-decay_factor * t / rt_b)
            tail += band_time * envelope
        onset_n = min(tail_n, int(0.05 * sr))
        onset_rms = float(np.sqrt(np.mean(tail[:onset_n] ** 2))) + 1e-12
        tail = tail * (target_onset_rms / onset_rms)
        h = np.zeros(total_n, dtype=np.float64)
        h[early_offset_samples:] = tail[:tail_n]
        return h

    seed_base = source_tail_seed(room.seed, source_id, 10)
    seed_dl = source_tail_seed(room.seed, source_id, 0)
    seed_dr = source_tail_seed(room.seed, source_id, 1)
    h_base = _build_ir(seed_base)
    h_diff_l = _build_ir(seed_dl)
    h_diff_r = _build_ir(seed_dr)
    h_left = h_base * (1.0 / (1.0 + diffuse_blend)) + diffuse_blend * h_diff_l
    h_right = h_base * (1.0 / (1.0 + diffuse_blend)) + diffuse_blend * h_diff_r

    meta = {
        "tail_length_s": round(total_n / sr, 4),
        "tail_noise_samples": tail_n,
        "early_offset_samples": early_offset_samples,
        "seeds": {"base": seed_base, "diffuse_left": seed_dl, "diffuse_right": seed_dr},
        "tail_diffuse_blend": diffuse_blend,
        "tail_onset_rms_target": target_onset_rms,
        "decay_db": decay_db,
        "per_band_rt_s": rt.rt60_bands,
    }
    return h_left, h_right, meta

