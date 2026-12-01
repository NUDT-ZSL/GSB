"""频谱片段加载、可用点筛选与形态特征计算。

缺失频点（valid 掩码为 0）与零/负强度频点不参与任何统计，
其数量以 n_missing / n_zero 显式记录，不做任何默认填补。
"""

import numpy as np

MIN_USABLE_CHANNELS = 8


def load_segment(path):
    data = np.load(path)
    freq = np.asarray(data["freq_mhz"], dtype=float)
    inten = np.asarray(data["intensity"], dtype=float)
    valid = np.asarray(data["valid"], dtype=int)
    if not (len(freq) == len(inten) == len(valid)):
        raise ValueError("freq_mhz/intensity/valid 长度不一致")
    return freq, inten, valid


def select_usable(freq, inten, valid):
    """返回 (可用频点, 可用强度, n_missing, n_zero)。缺失与零强度点被跳过。"""
    n_missing = int(np.sum(valid == 0))
    n_zero = int(np.sum((inten <= 0) & (valid == 1)))
    mask = (valid == 1) & (inten > 0)
    return freq[mask], inten[mask], n_missing, n_zero


def _detrended(freq, log_i):
    coef = np.polyfit(freq, log_i, 1)
    resid = log_i - np.polyval(coef, freq)
    return coef, resid


def model_features(freq, inten):
    """三个固定权重模型共用的输入特征向量（仅用可用频点）。"""
    log_i = np.log10(inten)
    med = float(np.median(inten))
    peak_ratio = float(np.max(inten) / med)
    occupancy = float(np.mean(inten > 5.0 * med))
    coef, resid = _detrended(freq, log_i)
    slope_per_100mhz = float(coef[0]) * 100.0
    ripple = float(np.std(resid))
    var = float(np.var(log_i))
    kurt = float(np.mean((log_i - log_i.mean()) ** 4) / var**2 - 3.0) if var > 0 else 0.0
    return [
        float(np.log10(peak_ratio)),
        occupancy,
        slope_per_100mhz,
        ripple,
        kurt,
    ]


def morphology(freq, inten, valid):
    """高分歧片段的频谱形态特征表条目。

    谱线宽度、窄带尖峰、连续谱斜率、带内起伏均只基于可用频点；
    缺失/零强度频点计数显式输出。可用点不足时特征置 null 并置标记。
    """
    n_total = int(len(valid))
    f, i, n_missing, n_zero = select_usable(freq, inten, valid)
    rec = {
        "n_channels_total": n_total,
        "n_missing": n_missing,
        "n_zero": n_zero,
        "n_used": int(len(f)),
        "degraded": False,
        "line_width_channels": None,
        "narrowband_spike": None,
        "peak_freq_mhz": None,
        "elevated_fraction": None,
        "continuum_slope_per_100mhz": None,
        "inband_ripple": None,
    }
    if len(f) < MIN_USABLE_CHANNELS:
        rec["degraded"] = True
        return rec

    med = float(np.median(i))
    thresh = 5.0 * med
    above = i > thresh
    peak_idx = int(np.argmax(i))
    lo = peak_idx
    while lo - 1 >= 0 and above[lo - 1]:
        lo -= 1
    hi = peak_idx
    while hi + 1 < len(i) and above[hi + 1]:
        hi += 1
    width = hi - lo + 1
    spike = bool(width <= 3 and float(i[peak_idx]) / med > 8.0)
    elevated = float(np.mean(i > 2.0 * med))

    cont_mask = np.ones(len(f), dtype=bool)
    cont_mask[lo : hi + 1] = False
    fc, ic = f[cont_mask], i[cont_mask]
    if len(fc) >= MIN_USABLE_CHANNELS:
        coef, resid = _detrended(fc, np.log10(ic))
        rec["continuum_slope_per_100mhz"] = round(float(coef[0]) * 100.0, 6)
        rec["inband_ripple"] = round(float(np.std(resid)), 6)
    else:
        rec["degraded"] = True

    rec["line_width_channels"] = int(width)
    rec["narrowband_spike"] = spike
    rec["peak_freq_mhz"] = round(float(f[peak_idx]), 6)
    rec["elevated_fraction"] = round(elevated, 6)
    return rec
