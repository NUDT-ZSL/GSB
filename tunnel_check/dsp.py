"""DSP 核心：扫频参考、互相关对齐、传递函数估计、最小相位逆滤波、分频带指标。"""
from __future__ import annotations

import numpy as np

EPS = 1e-12


def sweep_reference(cfg) -> np.ndarray:
    """固定线性扫频自检音（无随机性，配置固定则逐比特一致）。"""
    n = int(round(cfg.sweep_duration_s * cfg.sample_rate))
    t = np.arange(n, dtype=np.float64) / cfg.sample_rate
    k = (cfg.sweep_f1 - cfg.sweep_f0) / cfg.sweep_duration_s
    phase = 2.0 * np.pi * (cfg.sweep_f0 * t + 0.5 * k * t * t)
    sig = cfg.sweep_amplitude * np.sin(phase)
    fade = min(256, n // 10)
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, fade))
    sig[:fade] *= ramp
    sig[-fade:] *= ramp[::-1]
    return sig


def xcorr_align(ref: np.ndarray, sig: np.ndarray):
    """以发送波形为参考做互相关对齐，返回 (lag, confidence, second_peak_ratio)。"""
    n_valid = len(sig) - len(ref) + 1
    if n_valid < 1:
        return 0, 0.0, 0.0
    nfft = 1 << (len(sig) + len(ref) - 2).bit_length()
    corr = np.fft.irfft(np.fft.rfft(sig, nfft) * np.conj(np.fft.rfft(ref, nfft)), nfft)
    corr = corr[:n_valid]
    lag = int(np.argmax(corr))
    seg = sig[lag:lag + len(ref)]
    denom = np.linalg.norm(ref) * np.linalg.norm(seg) + EPS
    conf = float(corr[lag] / denom)
    excl = max(1, len(ref) // 4)
    lo, hi = max(0, lag - excl), min(n_valid, lag + excl + 1)
    rest = np.concatenate([corr[:lo], corr[hi:]]) if hi > lo else corr[:0]
    second = float(np.max(rest)) if rest.size else EPS
    second_ratio = float(corr[lag] / (abs(second) + EPS))
    return lag, conf, second_ratio


def _frames(sig: np.ndarray, frame: int, hop: int):
    if len(sig) < frame:
        return
    win = np.hanning(frame)
    for start in range(0, len(sig) - frame + 1, hop):
        yield sig[start:start + frame] * win


def transfer_function(ref: np.ndarray, aligned: np.ndarray, frame: int, hop: int):
    """频域比值法（Welch 平均）：H = sum(Y*conj(X)) / sum(|X|^2)。"""
    n_bins = frame // 2 + 1
    sxy = np.zeros(n_bins, dtype=np.complex128)
    sxx = np.zeros(n_bins, dtype=np.float64)
    for xw, yw in zip(_frames(ref, frame, hop), _frames(aligned, frame, hop)):
        x_spec = np.fft.rfft(xw)
        y_spec = np.fft.rfft(yw)
        sxy += y_spec * np.conj(x_spec)
        sxx += np.abs(x_spec) ** 2
    reg = 1e-8 * float(np.max(sxx))
    return sxy / (sxx + reg)


def neutralize_out_of_sweep(h_complex: np.ndarray, freqs: np.ndarray, cfg) -> np.ndarray:
    """扫频范围外的 H 估计不可信（参考信号能量趋零），置为中性 1.0，
    避免噪声被比值法放大后污染逆滤波器。"""
    out = h_complex.copy()
    out[(freqs < cfg.sweep_f0) | (freqs > cfg.sweep_f1)] = 1.0 + 0.0j
    return out


def band_response_db(h_complex: np.ndarray, freqs: np.ndarray, bands) -> list:
    out = []
    for lo, hi in bands:
        mask = (freqs >= lo) & (freqs < hi)
        mag = float(np.mean(np.abs(h_complex[mask]))) if mask.any() else 0.0
        out.append(20.0 * np.log10(mag + EPS))
    return out


def minphase_inverse(h_complex: np.ndarray, freqs: np.ndarray, cfg):
    """由 |H| 经实倒谱构造最小相位逆滤波器（Wiener 正则）。

    正则强度选择依据：eps = (|H|中位数 / (2*Gmax))^2，使任意频点逆增益不超过
    Gmax = max_inverse_gain_db。凹陷接近噪声底的频带不会被无界放大，
    避免把噪声底提升到掩盖真实信号的程度。
    """
    mag = np.abs(h_complex)
    sweep_mask = (freqs >= cfg.sweep_f0) & (freqs <= cfg.sweep_f1)
    ref_mag = float(np.median(mag[sweep_mask])) if sweep_mask.any() else float(np.median(mag))
    gmax = 10.0 ** (cfg.max_inverse_gain_db / 20.0)
    eps = (ref_mag / (2.0 * gmax)) ** 2
    n = (len(h_complex) - 1) * 2
    cep = np.fft.irfft(np.log(mag + EPS))
    cep[1:n // 2] *= 2.0
    cep[n // 2 + 1:] = 0.0
    h_min = np.exp(np.fft.rfft(cep))
    g = np.conj(h_min) / (np.abs(h_min) ** 2 + eps)
    return np.fft.irfft(g), eps


def minphase_from_mag(mag: np.ndarray) -> np.ndarray:
    """由幅度谱构造最小相位复谱（实倒谱法），供信道建模与逆滤波共用。"""
    n = (len(mag) - 1) * 2
    cep = np.fft.irfft(np.log(mag + EPS))
    cep[1:n // 2] *= 2.0
    cep[n // 2 + 1:] = 0.0
    return np.exp(np.fft.rfft(cep))


def apply_inverse(sig: np.ndarray, g: np.ndarray) -> np.ndarray:
    n = len(sig) + len(g) - 1
    nfft = 1 << (n - 1).bit_length()
    out = np.fft.irfft(np.fft.rfft(sig, nfft) * np.fft.rfft(g, nfft), nfft)
    return out[:len(sig)]


def _band_mask(freqs, lo, hi):
    return (freqs >= lo) & (freqs < hi)


def band_snr_db(ref: np.ndarray, comp: np.ndarray, cfg):
    """最小二乘拟合参考后取残差，分频带 SNR；返回 (snr_per_band, residual)。"""
    gain = float(np.dot(comp, ref) / (np.dot(ref, ref) + EPS))
    residual = comp - gain * ref
    freqs = np.fft.rfftfreq(len(ref), 1.0 / cfg.sample_rate)
    ref_spec = np.fft.rfft(ref)
    res_spec = np.fft.rfft(residual)
    snr = []
    for lo, hi in cfg.bands:
        mask = _band_mask(freqs, lo, hi)
        e_sig = float(np.sum(np.abs(ref_spec[mask]) ** 2))
        e_res = float(np.sum(np.abs(res_spec[mask]) ** 2))
        snr.append(10.0 * np.log10((e_sig + EPS) / (e_res + EPS)))
    return snr, residual


def thd_and_clip_per_band(comp: np.ndarray, raw: np.ndarray, cfg):
    """分帧估计 THD（补偿后信号帧内基频峰及 2/3/4 次谐波）与触顶削波占比。

    削波按峰值触顶样本计数，须在补偿前的原始回采上统计：
    逆滤波会把削波平台抹平，补偿后再数触顶会漏检。
    """
    frame, hop = cfg.frame_length, cfg.frame_hop
    freqs = np.fft.rfftfreq(frame, 1.0 / cfg.sample_rate)
    bin_hz = float(freqs[1] - freqs[0])
    clip_level = float(np.max(np.abs(raw))) if raw.size else 0.0
    touch = clip_level * (1.0 - cfg.clip_touch_rel_tol)
    thd_acc = [[] for _ in cfg.bands]
    clip_acc = [[] for _ in cfg.bands]
    harm_win = max(2, int(round(12.0 / bin_hz)))
    for start in range(0, len(comp) - frame + 1, hop):
        seg = comp[start:start + frame]
        clip_ratio = float(np.mean(np.abs(raw[start:start + frame]) >= touch))
        spec = np.abs(np.fft.rfft(seg * np.hanning(frame))) ** 2
        lo_bin = int(cfg.sweep_f0 / bin_hz)
        hi_bin = int(cfg.sweep_f1 / bin_hz)
        if hi_bin <= lo_bin:
            continue
        f_bin = lo_bin + int(np.argmax(spec[lo_bin:hi_bin]))
        band_idx = None
        for idx, (lo, hi) in enumerate(cfg.bands):
            if lo <= freqs[f_bin] < hi:
                band_idx = idx
                break
        if band_idx is None:
            continue
        fund = float(spec[f_bin])
        harm = 0.0
        for order in (2, 3, 4):
            c = f_bin * order
            if c >= len(spec):
                continue
            lo_w = max(0, c - harm_win)
            hi_w = min(len(spec), c + harm_win + 1)
            harm += float(np.sum(spec[lo_w:hi_w]))
        thd_acc[band_idx].append(float(np.sqrt(harm / (fund + EPS))))
        clip_acc[band_idx].append(clip_ratio)
    thd = [float(np.median(v)) if v else 0.0 for v in thd_acc]
    clip = [float(np.max(v)) if v else 0.0 for v in clip_acc]
    clip_total = float(np.mean(np.abs(raw) >= touch)) if raw.size else 0.0
    return thd, clip, clip_total


def aero_transient_frames(comp: np.ndarray, cfg) -> dict:
    """气动噪声宽频瞬时特征：多频带帧能量同时相对中位数抬升。"""
    frame, hop = cfg.frame_length, cfg.frame_hop
    band_energy = [[] for _ in cfg.bands]
    freqs = np.fft.rfftfreq(frame, 1.0 / cfg.sample_rate)
    masks = [_band_mask(freqs, lo, hi) for lo, hi in cfg.bands]
    n_frames = 0
    for seg in _frames(comp, frame, hop):
        spec = np.abs(np.fft.rfft(seg)) ** 2
        for idx, mask in enumerate(masks):
            band_energy[idx].append(float(np.sum(spec[mask])))
        n_frames += 1
    if n_frames == 0:
        return {"frames": 0, "max_run": 0, "span_s": 0.0, "wideband": False}
    energy = np.array(band_energy)
    baseline = np.median(energy, axis=1, keepdims=True) + EPS
    hot = energy > cfg.aero_energy_ratio * baseline
    wide = np.mean(hot, axis=0) >= cfg.aero_wideband_fraction
    max_run, run = 0, 0
    for flag in wide:
        run = run + 1 if flag else 0
        max_run = max(max_run, run)
    idx = np.flatnonzero(wide)
    span_s = float((idx[-1] - idx[0]) * hop / cfg.sample_rate) if idx.size else 0.0
    return {"frames": int(idx.size), "max_run": int(max_run), "span_s": span_s,
            "wideband": bool(max_run >= cfg.aero_min_frames)}


def impulse_crest(residual: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(residual ** 2))) + EPS
    return float(np.max(np.abs(residual)) / rms) if residual.size else 0.0
