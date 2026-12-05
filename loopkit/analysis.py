"""段落拍长估计与接合点鼓/贝斯相位分析。"""
from __future__ import annotations

import numpy as np
from scipy import signal as sps
from scipy.signal import find_peaks


def section_beat_seconds(section: dict, sample_rate: int) -> float:
    """依据演奏员标注的起止采样点与小节/拍数估计该段实际拍长（秒）。"""
    n_beats = int(section["bars"]) * int(section["beats_per_bar"])
    if n_beats <= 0:
        raise ValueError(f"段落 {section.get('id')} 拍数非法")
    return float(section["end_sample"] - section["start_sample"]) / n_beats / sample_rate


def target_beat_samples(cfg: dict) -> int:
    """统一循环时基的目标拍长（采样数，配置选取为整数精确值）。"""
    target = cfg["target"]
    beat_seconds = float(target["bar_seconds"]) / int(target["beats_per_bar"])
    return int(round(beat_seconds * int(cfg["sample_rate"])))


def sample_rate_onset_envelope(x: np.ndarray, energy_win: int = 64, smooth_win: int = 16) -> np.ndarray:
    """采样率分辨率的起振强度包络：短时能量正差分再平滑。"""
    x = np.asarray(x, dtype=np.float64)
    if energy_win < 2:
        energy_win = 2
    kernel = np.ones(energy_win, dtype=np.float64) / energy_win
    energy = np.convolve(x * x, kernel, mode="same")
    onset = np.maximum(np.diff(energy, prepend=energy[0]), 0.0)
    if smooth_win > 1:
        smooth = np.ones(smooth_win, dtype=np.float64) / smooth_win
        onset = np.convolve(onset, smooth, mode="same")
    return onset


def spectral_flux_envelope(x: np.ndarray, sample_rate: int, n_fft: int = 1024, hop: int = 64) -> tuple[np.ndarray, int]:
    """STFT 频谱通量起振包络（帧分辨率），返回包络与跳步。"""
    x = np.asarray(x, dtype=np.float64)
    window = np.hanning(n_fft)
    frames = []
    for start in range(0, max(1, len(x) - n_fft + 1), hop):
        seg = x[start : start + n_fft]
        if len(seg) < n_fft:
            seg = np.pad(seg, (0, n_fft - len(seg)))
        frames.append(np.abs(np.fft.rfft(seg * window)))
    magnitude = np.stack(frames, axis=0)
    flux = np.maximum(np.diff(magnitude, axis=0, prepend=magnitude[0]), 0.0).sum(axis=1)
    return flux, hop


def fit_grid_phase(env: np.ndarray, period: int, refine: bool = True) -> float:
    """在包络上拟合周期为 ``period`` 的节拍网格，返回首拍相对片段起点的相位（采样）。

    在 ``p in [0, period)`` 上最大化 ``sum_k env[p + k*period]``。
    对得分曲线做抛物线插值得到亚采样相位。
    """
    env = np.asarray(env, dtype=np.float64)
    period = int(period)
    if period <= 0 or len(env) < period:
        return 0.0
    scores = np.empty(period, dtype=np.float64)
    for phase in range(period):
        positions = np.arange(phase, len(env), period)
        scores[phase] = float(env[positions].sum())
    best = int(np.argmax(scores))
    if not refine or period < 5:
        return float(best)
    left = scores[(best - 1) % period]
    right = scores[(best + 1) % period]
    center = scores[best]
    denom = left - 2.0 * center + right
    if abs(denom) < 1e-30:
        return float(best)
    delta = 0.5 * (left - right) / denom
    delta = float(np.clip(delta, -1.0, 1.0))
    phase = best + delta
    if phase >= period:
        phase -= period
    if phase < 0:
        phase += period
    return phase


def cross_correlation_lag(ref: np.ndarray, mov: np.ndarray, max_lag: int) -> tuple[float, float]:
    """互相关估计 ``mov`` 相对 ``ref`` 的滞后（采样）。

    约定：返回值 ``lag > 0`` 表示 mov 的事件比 ref 晚 ``lag`` 个采样。
    使用采样率包络直接相关，并对峰值做抛物线插值。返回 (lag_float, peak_value)。
    """
    ref = np.asarray(ref, dtype=np.float64)
    mov = np.asarray(mov, dtype=np.float64)
    if len(ref) < 8 or len(mov) < 8:
        return 0.0, 0.0
    corr = sps.correlate(ref - ref.mean(), mov - mov.mean(), mode="full", method="auto")
    lags = sps.correlation_lags(len(ref), len(mov), mode="full")
    mask = np.abs(lags) <= max_lag
    if not np.any(mask):
        return 0.0, float(np.max(np.abs(corr)))
    corr_masked = corr[mask]
    lags_masked = lags[mask]
    peak_local = int(np.argmax(corr_masked))
    peak_idx_global = int(np.flatnonzero(mask)[peak_local])
    raw_lag = float(lags_masked[peak_local])
    peak_val = float(corr[peak_idx_global])
    if 0 < peak_idx_global < len(corr) - 1:
        a, b, c = corr[peak_idx_global - 1], corr[peak_idx_global], corr[peak_idx_global + 1]
        denom = a - 2.0 * b + c
        if abs(denom) > 1e-30:
            delta = float(np.clip(0.5 * (a - c) / denom, -1.0, 1.0))
            raw_lag = raw_lag + delta
    # correlation_lags 的符号约定：mov 晚于 ref 时返回负 lag，这里取反为
    # “mov 相对 ref 的滞后（正=mov 更晚）”。
    return -raw_lag, peak_val


def transient_envelope(x: np.ndarray, smooth: int = 8) -> np.ndarray:
    """尖锐攻击瞬态包络：样本差分（高通）整流 + 极短平滑。"""
    x = np.asarray(x, dtype=np.float64)
    high = np.diff(x, prepend=x[0])
    env = np.abs(high)
    if smooth and smooth > 1:
        env = np.convolve(env, np.ones(smooth, dtype=np.float64) / smooth, mode="same")
    return env


def refined_peak_position(env: np.ndarray, lo: int, hi: int) -> float:
    """在 ``[lo, hi)`` 内找包络峰并做抛物线亚采样细化。"""
    lo = max(0, int(lo))
    hi = min(len(env), int(hi))
    if hi <= lo:
        return float(lo)
    segment = env[lo:hi]
    peak = int(np.argmax(segment)) + lo
    if 0 < peak < len(env) - 1:
        a, b, c = env[peak - 1], env[peak], env[peak + 1]
        denom = a - 2.0 * b + c
        if abs(denom) > 1e-30:
            shift = float(np.clip(0.5 * (a - c) / denom, -1.0, 1.0))
            return float(peak + shift)
    return float(peak)


def relative_transient_lag(
    ref: np.ndarray,
    mov: np.ndarray,
    max_lag: int = 300,
    smooth: int = 8,
) -> tuple[float, float]:
    """用攻击瞬态包络互相关估计 ``mov`` 相对 ``ref`` 的滞后（正=mov 晚）。"""
    env_ref = transient_envelope(ref, smooth=smooth)
    env_mov = transient_envelope(mov, smooth=smooth)
    return cross_correlation_lag(env_ref, env_mov, max_lag)


def post_alignment_residual(
    loop_drums: np.ndarray,
    loop_bass: np.ndarray,
    start_sample: int,
    beat_samples: int,
    sample_rate: int = 44100,
    window_beats: int = 4,
) -> dict:
    """在装配后的循环接合窗上复测鼓/贝斯分拍偏差（采样，绝对值越小越对齐）。"""
    window_len = min(window_beats * int(beat_samples), len(loop_drums))
    drum_seg = circular_take_local(loop_drums, start_sample, window_len)
    bass_seg = circular_take_local(loop_bass, start_sample, window_len)
    lag, peak = relative_transient_lag(drum_seg, bass_seg, max_lag=min(400, beat_samples // 4))
    return {"residual_samples": abs(float(lag)), "signed_lag_samples": float(lag), "cc_peak": float(peak)}


def circular_take_local(x: np.ndarray, start: int, length: int) -> np.ndarray:
    n = len(x)
    start = int(start) % n
    idx = (np.arange(length) + start) % n
    return np.asarray(x)[idx]


def band_flux_envelope(
    x: np.ndarray,
    sample_rate: int,
    n_fft: int = 1024,
    hop: int = 64,
    f_lo: float = 0.0,
    f_hi: float | None = None,
) -> tuple[np.ndarray, int]:
    """分频段 STFT 频谱通量包络（帧分辨率），返回 (flux, hop)。"""
    x = np.asarray(x, dtype=np.float64)
    window = np.hanning(n_fft)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    band = np.ones(len(freqs), dtype=bool)
    if f_lo and f_lo > 0:
        band &= freqs >= f_lo
    if f_hi is not None:
        band &= freqs <= f_hi
    frames = []
    for start in range(0, max(1, len(x) - n_fft + 1), hop):
        segment = x[start : start + n_fft]
        if len(segment) < n_fft:
            segment = np.pad(segment, (0, n_fft - len(segment)))
        frames.append(np.abs(np.fft.rfft(segment * window)[band]))
    magnitude = np.stack(frames, axis=0)
    flux = np.maximum(np.diff(magnitude, axis=0, prepend=magnitude[:1]), 0.0).sum(axis=1)
    return flux, hop


def flux_peak_times(
    x: np.ndarray,
    sample_rate: int,
    beat_samples: int,
    n_fft: int = 1024,
    hop: int = 64,
    f_lo: float = 0.0,
    f_hi: float | None = None,
    prominence: float = 0.08,
    height: float = 0.10,
) -> tuple[np.ndarray, np.ndarray]:
    """在分频段通量上拾取起振峰，抛物线亚帧细化，返回采样时刻与采样率包络。"""
    flux, hop = band_flux_envelope(x, sample_rate, n_fft, hop, f_lo, f_hi)
    normalized = flux / (float(np.max(flux)) + 1e-12)
    min_distance_frames = max(8, int(0.45 * beat_samples / hop))
    peaks, _ = find_peaks(
        normalized,
        distance=min_distance_frames,
        prominence=prominence,
        height=height,
    )
    times = []
    for peak in peaks:
        refinement = 0.0
        if 0 < peak < len(normalized) - 1:
            a, b, c = normalized[peak - 1], normalized[peak], normalized[peak + 1]
            denom = a - 2.0 * b + c
            if abs(denom) > 1e-30:
                refinement = float(np.clip(0.5 * (a - c) / denom, -1.0, 1.0))
        times.append((float(peak) + refinement) * hop)
    times = np.asarray(times, dtype=np.float64)
    sample_env = np.interp(np.arange(len(x)), np.arange(len(flux)) * hop, flux)
    return times, sample_env


def grid_phase_vote(peak_times: np.ndarray, period: int, tolerance: float = 350.0) -> tuple[float, int]:
    """对峰位做 ``mod period`` 网格投票，返回聚类中心相位与支持峰数。"""
    period = int(period)
    if len(peak_times) == 0:
        return 0.0, 0
    mods = np.mod(np.asarray(peak_times, dtype=np.float64), period)
    best_phase = float(np.median(mods))
    best_support = -1
    for candidate in mods:
        circular_dist = np.abs(((mods - candidate + period / 2.0) % period) - period / 2.0)
        members = mods[circular_dist < tolerance]
        support = int(len(members))
        if support > best_support:
            best_support = support
            angles = 2.0 * np.pi * members / period
            phase = float(
                np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles))) * period / (2.0 * np.pi)
            )
            best_phase = phase % period
    return best_phase, best_support


def beat_phase_of_track(
    audio_head: np.ndarray,
    beat_samples: int,
    sample_rate: int = 44100,
    energy_win: int = 64,
    band: tuple[float, float | None] = (0.0, None),
) -> dict:
    """估计片段头部的首拍网格相位（采样）。优先用通量峰投票，失败回退能量网格。"""
    peak_times, flux_env = flux_peak_times(
        audio_head,
        sample_rate,
        beat_samples,
        f_lo=band[0],
        f_hi=band[1],
    )
    phase, support = grid_phase_vote(peak_times, beat_samples)
    if support < 2:
        env = sample_rate_onset_envelope(audio_head, energy_win=energy_win)
        phase = fit_grid_phase(env, beat_samples)
        envelope = env
    else:
        envelope = flux_env
    return {
        "phase_samples": float(phase),
        "support_peaks": int(support),
        "peak_times": peak_times.tolist(),
        "envelope": envelope,
    }


def detect_joint_phase(
    drums_head: np.ndarray,
    bass_head: np.ndarray,
    beat_samples: int,
    energy_win: int = 64,
    sample_rate: int = 44100,
) -> dict:
    """计算接合点鼓轨与贝斯轨的相位差（重映射后片段头部）。

    主方法：对两条轨的攻击瞬态包络（样本差分整流 + 短平滑）在首个半拍窗口内
    做抛物线峰定位，取峰位差 ``delta = phi_b - phi_d``（正=贝斯滞后）。
    两轨经同一伸缩比与同一相位声码器，PV 引入的公共定时偏移在差值中抵消。
    另用瞬态包络互相关（±1/4 拍）给出独立交叉验证 ``cc_lag_samples``。
    """
    beat_samples = int(beat_samples)
    search_hi = max(64, beat_samples // 2)
    drum_env = transient_envelope(drums_head)
    bass_env = transient_envelope(bass_head)
    phi_d = refined_peak_position(drum_env, 0, search_hi)
    phi_b = refined_peak_position(bass_env, 0, search_hi)
    delta = float(phi_b - phi_d)
    cc_lag, cc_peak = relative_transient_lag(
        drums_head, bass_head, max_lag=min(300, beat_samples // 4)
    )
    return {
        "drum_phase_samples": phi_d,
        "bass_phase_samples": phi_b,
        "phase_diff_samples": delta,
        "cc_lag_samples": float(cc_lag),
        "cc_peak": cc_peak,
        "method": "first_transient_peak+cc",
    }


