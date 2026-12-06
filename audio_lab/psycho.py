"""心理声学：临界频带、掩蔽阈值曲线与感知熵。

模型是显式、确定性的，纯音核对脚本（``verify.py``）会用独立重写的
解析公式核对本模块由 FFT 能量积分得到的曲线。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

import numpy as np

from . import config as C


# ---------------------------------------------------------------------------
# Bark / 临界频带
# ---------------------------------------------------------------------------

def bark_hz(freq_hz: np.ndarray | float) -> np.ndarray:
    """Zwicker 近似 Bark 标度。"""
    f = np.asarray(freq_hz, dtype=np.float64)
    return 13.0 * np.arctan(0.00075 * f) + 3.5 * np.arctan((f / 1300.0) ** 2)


def band_centers(edges_hz: Tuple[float, ...] = C.CRITICAL_EDGES_HZ) -> np.ndarray:
    edges = np.asarray(edges_hz, dtype=np.float64)
    return np.sqrt(edges[:-1] * edges[1:])


def band_index_for_freqs(freqs: np.ndarray,
                          edges_hz: Tuple[float, ...] = C.CRITICAL_EDGES_HZ) -> np.ndarray:
    """把频率数组映射到临界频带序号（最后一个边界含 Nyquist）。"""
    edges = np.asarray(edges_hz, dtype=np.float64)
    idx = np.searchsorted(edges, freqs, side="right") - 1
    idx = np.clip(idx, 0, len(edges) - 2)
    # 恰好落在最后一个边界（Nyquist）的点归入最后一带
    idx = np.where(freqs >= edges[-1], len(edges) - 2, idx)
    return idx.astype(np.int64)


@dataclass
class BandLayout:
    edges_hz: np.ndarray
    centers_hz: np.ndarray
    bark_centers: np.ndarray
    n_bands: int
    mdct_bin_ranges: List[Tuple[int, int]]  # 每带 (bin_lo, bin_hi_exclusive)

    def band_of_mdct_bin(self, j: int) -> int:
        for b, (lo, hi) in enumerate(self.mdct_bin_ranges):
            if lo <= j < hi:
                return b
        return self.n_bands - 1


def build_band_layout(sr: int = C.SAMPLE_RATE,
                       mdct_bins: int = C.MDCT_BINS) -> BandLayout:
    edges = np.asarray(C.CRITICAL_EDGES_HZ, dtype=np.float64)
    centers = band_centers(C.CRITICAL_EDGES_HZ)
    bark_c = bark_hz(centers)

    bin_freqs = (np.arange(mdct_bins) + 0.5) * sr / (2.0 * mdct_bins)
    bin_band = band_index_for_freqs(bin_freqs, C.CRITICAL_EDGES_HZ)
    ranges: List[Tuple[int, int]] = []
    for b in range(len(edges) - 1):
        js = np.where(bin_band == b)[0]
        if js.size == 0:
            # 理论上不会发生；为安全起见分配最近的单个 bin
            j_near = int(np.argmin(np.abs(bin_freqs - centers[b])))
            ranges.append((j_near, j_near + 1))
        else:
            ranges.append((int(js[0]), int(js[-1] + 1)))
    return BandLayout(edges_hz=edges, centers_hz=centers, bark_centers=bark_c,
                      n_bands=len(edges) - 1, mdct_bin_ranges=ranges)


# ---------------------------------------------------------------------------
# 电平与掩蔽模型
# ---------------------------------------------------------------------------

def quiet_threshold_db(freq_hz: np.ndarray | float) -> np.ndarray:
    """绝对听阈近似公式（dB SPL 风格），高频端做下限保护。"""
    f_khz = np.asarray(freq_hz, dtype=np.float64) / 1000.0
    safe = np.maximum(f_khz, 1e-6)
    q = (3.64 * safe ** (-0.8)
         + 6.5 * np.exp(-0.6 * (f_khz - 3.3) ** 2)
         - 0.001 * (f_khz - 30.0) ** 2)
    return np.maximum(q, C.QUIET_FLOOR_DB)


def db_to_lsb_rms(level_db: np.ndarray | float) -> np.ndarray:
    """SPL 风格 dB -> int16 LSB RMS 幅度。"""
    return C.INT16_SCALE * 10.0 ** ((np.asarray(level_db, dtype=np.float64) - C.SPL_CALIB_DB) / 20.0)


def lsb_rms_to_db(rms_lsb: np.ndarray | float) -> np.ndarray:
    rms = np.maximum(np.asarray(rms_lsb, dtype=np.float64), 1e-12)
    return C.SPL_CALIB_DB + 20.0 * np.log10(rms / C.INT16_SCALE)


def assemble_masking_curve(levels_db: np.ndarray,
                            centers_hz: np.ndarray,
                            bark_centers: np.ndarray) -> np.ndarray:
    """由各临界带掩蔽声电平组装掩蔽阈值曲线（dB）。

    T[b] = max( Q(fc[b]), max_m L[m] + spread(z_b-z_m) - OFFSET )
    """
    levels = np.asarray(levels_db, dtype=np.float64)
    n_bands = centers_hz.size
    threshold = quiet_threshold_db(centers_hz)
    for m in range(n_bands):
        if not np.isfinite(levels[m]) or levels[m] <= -200.0:
            continue
        dz = bark_centers - bark_centers[m]
        spread = np.where(
            dz >= 0.0,
            -C.SPREAD_UP_DB_PER_BARK * dz,
            C.SPREAD_DOWN_DB_PER_BARK * dz,  # dz<0，结果为负
        )
        candidate = levels[m] + spread - C.MASK_OFFSET_DB
        threshold = np.maximum(threshold, candidate)
    return np.maximum(threshold, C.QUIET_FLOOR_DB)


def fft_band_rms_lsb(wave_i16: np.ndarray, sr: int = C.SAMPLE_RATE,
                      edges_hz: Tuple[float, ...] = C.CRITICAL_EDGES_HZ
                      ) -> np.ndarray:
    """整段 FFT 临界带 RMS（int16 LSB 单位），矩形窗、单侧功率归一化。"""
    x = wave_i16.astype(np.float64)
    n = x.size
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    band_idx = band_index_for_freqs(freqs, edges_hz)
    n_bands = len(edges_hz) - 1
    rms = np.zeros(n_bands, dtype=np.float64)
    power_factor = 2.0 / (n * n)
    for b in range(n_bands):
        mask = band_idx == b
        p2 = float(np.sum(np.abs(spec[mask]) ** 2))
        rms[b] = np.sqrt(power_factor * p2)
    return rms


def stft_band_rms_lsb(wave_i16: np.ndarray, sr: int = C.SAMPLE_RATE,
                       win_len: int = C.STFT_WIN, hop: int = C.STFT_HOP,
                       edges_hz: Tuple[float, ...] = C.CRITICAL_EDGES_HZ
                       ) -> Tuple[np.ndarray, np.ndarray]:
    """分帧 Hann STFT 临界带 RMS（LSB 单位），返回 (rms_fk [T,B], frame_centers_sample)。"""
    x = wave_i16.astype(np.float64)
    n = x.size
    win = np.hanning(win_len)
    coherent_gain_sq = float(np.sum(win) ** 2)
    n_frames = max(1, int(np.ceil(max(0, n - win_len) / hop)) + 1)
    padded = np.zeros(n_frames * hop + win_len, dtype=np.float64)
    padded[:n] = x
    freqs = np.fft.rfftfreq(win_len, d=1.0 / sr)
    band_idx = band_index_for_freqs(freqs, edges_hz)
    n_bands = len(edges_hz) - 1
    rms_fk = np.zeros((n_frames, n_bands), dtype=np.float64)
    centers = np.zeros(n_frames, dtype=np.int64)
    for k in range(n_frames):
        start = k * hop
        frame = padded[start:start + win_len] * win
        spec = np.fft.rfft(frame)
        for b in range(n_bands):
            mask = band_idx == b
            p2 = float(np.sum(np.abs(spec[mask]) ** 2))
            rms_fk[k, b] = np.sqrt(2.0 * p2 / coherent_gain_sq)
        centers[k] = start + win_len // 2
    return rms_fk, centers


# ---------------------------------------------------------------------------
# 段级心理声学特征
# ---------------------------------------------------------------------------

@dataclass
class PsychoFeatures:
    segment_id: str
    layout: BandLayout
    band_rms_lsb: np.ndarray          # (B,) 整段
    band_levels_db: np.ndarray        # (B,)
    mask_threshold_db: np.ndarray     # (B,)
    mask_threshold_lsb: np.ndarray    # (B,)
    complexity_index: float           # 逐带 log2(1+能量/掩蔽功率) 求和
    per_band_complexity: np.ndarray   # (B,)
    frame_rms_lsb: np.ndarray          # (T,B)
    frame_centers: np.ndarray         # (T,)
    frame_mask_db: np.ndarray         # (T,B)
    frame_mask_lsb: np.ndarray         # (T,B)
    perceptual_entropy_bits: float    # 帧-带 log 比积分（静音为 0，噪声大）

    def curve_payload(self) -> Dict[str, Any]:
        return {
            "edges_hz": [float(x) for x in self.layout.edges_hz],
            "centers_hz": [round(float(x), 2) for x in self.layout.centers_hz],
            "bark_centers": [round(float(x), 4) for x in self.layout.bark_centers],
            "band_rms_lsb": [round(float(x), 3) for x in self.band_rms_lsb],
            "band_levels_db": [round(float(x), 3) for x in self.band_levels_db],
            "mask_threshold_db": [round(float(x), 3) for x in self.mask_threshold_db],
            "mask_threshold_lsb": [round(float(x), 2) for x in self.mask_threshold_lsb],
            "per_band_complexity": [round(float(x), 6) for x in self.per_band_complexity],
        }


def compute_psycho(segment_id: str, wave_i16: np.ndarray,
                    sr: int = C.SAMPLE_RATE) -> PsychoFeatures:
    """计算一个段的完整心理声学特征。"""
    layout = build_band_layout(sr)

    rms_lsb = fft_band_rms_lsb(wave_i16, sr, C.CRITICAL_EDGES_HZ)
    levels_db = lsb_rms_to_db(rms_lsb)
    thr_db = assemble_masking_curve(levels_db, layout.centers_hz, layout.bark_centers)
    thr_lsb = db_to_lsb_rms(thr_db)

    ratio_db = levels_db - thr_db  # = 10log10(P/Tpow)
    per_band = np.log2(1.0 + 10.0 ** (ratio_db / 10.0))
    complexity_index = float(np.sum(per_band))

    frame_rms, centers = stft_band_rms_lsb(wave_i16, sr)
    frame_levels = lsb_rms_to_db(frame_rms)
    n_frames = frame_rms.shape[0]
    frame_mask_db = np.zeros_like(frame_levels)
    for k in range(n_frames):
        frame_mask_db[k] = assemble_masking_curve(
            frame_levels[k], layout.centers_hz, layout.bark_centers
        )
    frame_mask_lsb = db_to_lsb_rms(frame_mask_db)

    # 感知熵：帧-临界带能量相对掩蔽阈值的对数比特估计
    p_frame = frame_rms ** 2
    t_frame = frame_mask_lsb ** 2 + C.QUALITY_T0_LSB ** 2
    pe_cells = np.log2(1.0 + p_frame / t_frame)
    perceptual_entropy_bits = float(np.sum(np.maximum(pe_cells, 0.0)))

    return PsychoFeatures(
        segment_id=segment_id,
        layout=layout,
        band_rms_lsb=rms_lsb,
        band_levels_db=levels_db,
        mask_threshold_db=thr_db,
        mask_threshold_lsb=thr_lsb,
        complexity_index=complexity_index,
        per_band_complexity=per_band,
        frame_rms_lsb=frame_rms,
        frame_centers=centers,
        frame_mask_db=frame_mask_db,
        frame_mask_lsb=frame_mask_lsb,
        perceptual_entropy_bits=perceptual_entropy_bits,
    )


# ---------------------------------------------------------------------------
# 纯音掩蔽解析值（供 verify 独立核对；模型常数与 config 一致）
# ---------------------------------------------------------------------------

def analytic_pure_tone_curve(freq_hz: float, peak_i16: int,
                              sr: int = C.SAMPLE_RATE
                              ) -> Dict[str, np.ndarray]:
    """人工纯音掩蔽样本的解析掩蔽曲线（直接由频率/幅度参数计算）。

    返回各临界带解析阈值 dB 与纯音所在带序号。
    """
    layout = build_band_layout(sr)
    rms_lsb = peak_i16 / np.sqrt(2.0)  # 正弦峰值 -> RMS（LSB）
    tone_db = C.SPL_CALIB_DB + 20.0 * np.log10(rms_lsb / C.INT16_SCALE)
    tone_band = int(np.argmin(np.abs(layout.centers_hz - freq_hz)))
    levels = np.full(layout.n_bands, -300.0)
    levels[tone_band] = tone_db
    thr = assemble_masking_curve(levels, layout.centers_hz, layout.bark_centers)
    return {"threshold_db": thr, "tone_band": tone_band, "tone_level_db": tone_db,
            "centers_hz": layout.centers_hz, "bark_centers": layout.bark_centers}
