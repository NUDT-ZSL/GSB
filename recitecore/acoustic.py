"""轻量声学比对：基频调型识别声调 + 共振峰谱包络比对音节 + 短促特征。

面向本题库的 16 kHz 合成朗读（共振峰塑形谐波源），同时是不依赖外部模型的
通用信号分析：基频用归一化自相关，谱包络用 FFT 平滑后与韵母共振峰模板比较。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from .phonology import (SR, F0_HIGH, F0_LOW, TONE_CONTOURS, Reading,
                        formants_for_syllable, parse_syllable, normalize_pinyin,
                        split_initial_final)
from .align import CharAlignment


@dataclass
class AcousticVerdict:
    pos: int
    aligned: bool
    tone_pred: Optional[int]
    tone_conf: float
    segment_pinyin: Optional[str]
    segment_score: float
    short_pred: bool
    expected_match: bool
    reason: str
    confidence: float
    decoded: Optional[dict]
    formant_distance: float = 1e9
    formants: Optional[list] = None
    unreliable: bool = False

    def to_dict(self) -> dict:
        return self.__dict__


def _frame_f0(frame: np.ndarray, sr: int) -> tuple[float, float]:
    x = frame.astype(np.float64)
    x = x - np.mean(x)
    if np.sqrt(np.mean(x ** 2)) < 1e-4:
        return 0.0, 0.0
    corr = np.correlate(x, x, mode="full")[len(x) - 1:]
    if corr[0] <= 0:
        return 0.0, 0.0
    lo = int(sr / 400.0)   # 400 Hz
    hi = int(sr / 70.0)    # 70 Hz
    hi = min(hi, len(corr) - 1)
    if lo >= hi:
        return 0.0, 0.0
    seg = corr[lo:hi]
    k = int(np.argmax(seg)) + lo
    clarity = float(corr[k] / corr[0])
    if clarity < 0.28:
        return 0.0, clarity
    # 抛物线插值
    if 0 < k < len(corr) - 1:
        a, b, c = corr[k - 1], corr[k], corr[k + 1]
        denom = (a - 2 * b + c)
        shift = 0.5 * (a - c) / denom if denom != 0 else 0.0
        lag = k + float(np.clip(shift, -1, 1))
    else:
        lag = k
    return sr / max(lag, 1.0), clarity


def f0_contour(x: np.ndarray, sr: int, start: float, end: float,
                windows: int = 6) -> tuple[np.ndarray, float]:
    a = int(max(0, start * sr))
    b = int(min(len(x), end * sr))
    region = x[a:b]
    if len(region) < int(0.05 * sr):
        return np.array([]), 0.0
    win_len = min(len(region), int(0.05 * sr))
    f0s: list[float] = []
    clarities: list[float] = []
    for w in range(windows):
        center = int((w + 0.5) / windows * len(region))
        s = max(0, center - win_len // 2)
        frame = region[s:s + win_len]
        if len(frame) < win_len // 2:
            continue
        f0, cl = _frame_f0(frame, sr)
        if f0 > 0:
            f0s.append(f0)
            clarities.append(cl)
    if not f0s:
        return np.array([]), 0.0
    return np.array(f0s, dtype=np.float64), float(np.mean(clarities))


def _five_of_f0(f0: np.ndarray) -> np.ndarray:
    five = 5.0 * (f0 - F0_LOW) / (F0_HIGH - F0_LOW)
    return np.clip(five, 0.0, 5.0)


def classify_tone(f0: np.ndarray, duration: float) -> tuple[int, float]:
    """把基频曲线匹配到 1/2/3/4/0 调值模板，返回 (声调, 置信度)。"""
    if len(f0) < 2:
        return 0, 0.2
    order = np.argsort(np.linspace(0, 1, len(f0)))
    f = f0[order]
    five = _five_of_f0(f)
    t_obs = np.linspace(0, 1, len(five))
    best_tone, best_err = 1, 1e9
    for tone, pts in TONE_CONTOURS.items():
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        template = np.interp(t_obs, xs, ys)
        # 允许整体五度偏移（说话人基频差异），比较形状为主
        err = float(np.sqrt(np.mean((five - template) ** 2)))
        if tone == 0 and duration > 0.22:
            err += 1.5  # 轻声模板只适合短音节
        if err < best_err:
            best_err, best_tone = err, tone
    conf = float(np.clip(1.0 - best_err / 2.2, 0.0, 1.0))
    return best_tone, conf


def spectral_envelope(x: np.ndarray, sr: int, start: float, end: float,
                      n_fft: int = 1024) -> tuple[np.ndarray, np.ndarray]:
    a = int(max(0, start * sr))
    b = int(min(len(x), end * sr))
    region = x[a:b].astype(np.float64)
    if len(region) < 64:
        return np.array([]), np.array([])
    # 取中间 60% 的稳定段做平均谱
    m0 = int(len(region) * 0.2)
    m1 = int(len(region) * 0.8)
    nucleus = region[m0:m1] if m1 - m0 > 64 else region
    win = np.hanning(min(n_fft, len(nucleus)))
    frames = []
    step = max(1, len(nucleus) // 4)
    for s in range(0, max(1, len(nucleus) - len(win) + 1), step):
        fr = nucleus[s:s + len(win)] * win[:len(nucleus[s:s + len(win)])]
        if len(fr) == len(win):
            spec = np.abs(np.fft.rfft(fr, n=n_fft))
            frames.append(spec)
    if not frames:
        spec = np.abs(np.fft.rfft(nucleus * np.hanning(len(nucleus)), n=n_fft))
        frames = [spec]
    mag = np.mean(frames, axis=0) + 1e-8
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    # 平滑掉谐波梳（约 180Hz 窗）
    bw = max(1, int(180.0 / (sr / n_fft)))
    kernel = np.ones(bw) / bw
    env = np.convolve(mag, kernel, mode="same") + 1e-8
    return freqs, env


def formant_template(pinyin: str, freqs: np.ndarray) -> np.ndarray:
    f1, f2, f3, nasal = formants_for_syllable(pinyin)
    f = freqs
    tilt = (f / 700.0 + 1e-6) ** (-0.85)
    env = tilt.copy()
    for ff, width, gain in ((f1, 95.0, 1.15), (f2, 120.0, 0.85), (f3, 170.0, 0.4)):
        env += gain * np.exp(-((f - ff) / width) ** 2)
    if nasal:
        env += 0.5 * np.exp(-((f - 260.0) / 80.0) ** 2)
    return env + 1e-8


def envelope_score(freqs: np.ndarray, env: np.ndarray, pinyin: str) -> float:
    if len(freqs) == 0:
        return 0.0
    mask = (freqs >= 80) & (freqs <= 4000)
    if mask.sum() < 16:
        return 0.0
    obs = np.log(env[mask])
    tpl = np.log(formant_template(pinyin, freqs)[mask])
    obs = obs - obs.mean()
    tpl = tpl - tpl.mean()
    denom = float(np.linalg.norm(obs) * np.linalg.norm(tpl))
    if denom < 1e-9:
        return 0.0
    return float(np.clip(np.dot(obs, tpl) / denom, -1.0, 1.0))


def _smooth_vec(y: np.ndarray, bw: int) -> np.ndarray:
    k = np.ones(max(1, bw)) / max(1, bw)
    return np.convolve(y, k, mode="same")


def forward_rmse(freqs: np.ndarray, env: np.ndarray, pinyin: str, f0_mean: float) -> float:
    """用与合成器一致的共振峰/谐波包络前向模型，比较实测平滑谱的对数距离。"""
    mask = (freqs >= 100) & (freqs <= 3800)
    if mask.sum() < 16:
        return 9.9
    f = freqs[mask]
    obs = np.log(env[mask] + 1e-8)
    f1, f2, f3, nasal = formants_for_syllable(pinyin)
    model = (f / 700.0 + 1e-6) ** (-0.85)
    for ff, width, gain in ((f1, 95.0, 1.15), (f2, 120.0, 0.85), (f3, 170.0, 0.4)):
        model += gain * np.exp(-((f - ff) / width) ** 2)
    if nasal:
        model += 0.5 * np.exp(-((f - 260.0) / 80.0) ** 2)
    model = model / max(float(model.max()), 1e-9)
    roll = np.maximum(f / max(f0_mean, 60.0), 1.0) ** (-0.35)
    tpl = np.log(model * roll + 1e-8)
    obs = _smooth_vec(obs, 12)
    tpl = _smooth_vec(tpl, 12)
    a = obs - obs.mean()
    b = tpl - tpl.mean()
    return float(np.sqrt(np.mean((a - b) ** 2)))


def _offset_abruptness(x: np.ndarray, sr: int, start: float, end: float) -> float:
    """音节末端能量骤降程度（入声短促收束）。"""
    a = int(max(0, (end - 0.12) * sr))
    b = int(min(len(x), end * sr))
    if b - a < 16:
        return 0.0
    tail = np.sqrt(np.mean(x[a:b] ** 2)) + 1e-6
    head_a = int(max(0, start * sr))
    head_b = int(min(len(x), (start + 0.12) * sr))
    head = np.sqrt(np.mean(x[head_a:head_b] ** 2)) + 1e-6
    return float(np.clip(1.0 - tail / head, 0.0, 1.0))


def estimate_formants(freqs: np.ndarray, env: np.ndarray) -> list[Optional[float]]:
    """从平滑谱包络的共振峰隆起中估计 F1/F2/F3（带通最强峰）。"""
    if len(freqs) < 32:
        return [None, None, None]
    loge = np.log(env + 1e-8)
    df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 16.0
    bw = max(5, int(700.0 / max(df, 1.0)))
    baseline = np.convolve(loge, np.ones(bw) / bw, mode="same")
    resid = loge - baseline

    def peak_in(lo: float, hi: float) -> Optional[float]:
        m = (freqs >= lo) & (freqs <= hi)
        f = freqs[m]
        r = resid[m]
        if len(f) == 0:
            return None
        k = int(np.argmax(r))
        lo_k, hi_k = max(0, k - 2), min(len(r), k + 3)
        weights = np.exp(np.clip(r[lo_k:hi_k] - r[k], -3, 0) * 2.0)
        ff = f[lo_k:hi_k]
        if weights.sum() <= 0:
            return float(f[k])
        return float(np.sum(ff * weights) / np.sum(weights))

    return [peak_in(220, 1050), peak_in(800, 2700), peak_in(2100, 3800)]


def formant_distance(obs: list[Optional[float]], pinyin: str) -> float:
    target = formants_for_syllable(pinyin)
    scales = (150.0, 230.0, 280.0)
    dists = []
    for o, t, s in zip(obs, target[:3], scales):
        if o is not None:
            dists.append(((o - t) / s) ** 2)
    if not dists:
        return 9.9
    return float(np.sqrt(np.mean(dists)))


def analyze_char(x: np.ndarray, sr: int, align: CharAlignment,
                 expected: Reading, alternatives: Optional[list[Reading]] = None
                 ) -> AcousticVerdict:
    pos = align.pos
    if not align.aligned:
        return AcousticVerdict(pos, False, None, 0.0, None, 0.0, False,
                               False, "alignment_failed", 0.0, None)

    dur = max(0.05, align.end - align.start)
    f0, f0_conf = f0_contour(x, sr, align.start, align.end)
    tone_pred, tone_conf = classify_tone(f0, dur) if len(f0) >= 2 else (None, 0.0)
    f0_mean = float(np.mean(f0)) if len(f0) else 160.0

    freqs, env = spectral_envelope(x, sr, align.start, align.end)
    expected_py = normalize_pinyin(expected.pinyin)
    score_exp = envelope_score(freqs, env, expected_py)
    rmse_exp = forward_rmse(freqs, env, expected_py, f0_mean)

    alts = alternatives or []
    scored = [(expected_py, score_exp)]
    seg_mismatch_alt: Optional[Reading] = None
    for alt in alts:
        ap = normalize_pinyin(alt.pinyin)
        if ap and ap != expected_py:
            sa = envelope_score(freqs, env, ap)
            scored.append((ap, sa))
            rmse_alt = forward_rmse(freqs, env, ap, f0_mean)
            # 只在韵母确实不同的候选间做段音竞争；同韵母的多音字差异主要由声调承载
            exp_final = split_initial_final(expected_py)[1]
            alt_final = split_initial_final(ap)[1]
            if exp_final != alt_final and sa > score_exp + 0.02 and rmse_alt < rmse_exp - 0.02:
                seg_mismatch_alt = alt
    scored.sort(key=lambda t: t[1], reverse=True)
    seg_best, seg_best_score = scored[0]
    seg_ok = score_exp >= 0.40 and seg_mismatch_alt is None

    # 声学可靠性闸门：基频清晰度极低或几乎无法提取调型时，不做硬性判错
    unreliable = (len(f0) < 2) or (f0_conf < 0.22 and tone_conf < 0.45)

    abrupt = _offset_abruptness(x, sr, align.start, align.end)
    short_pred = dur <= 0.24 or (dur <= 0.30 and abrupt >= 0.55)

    # 声调一致性
    if expected.neutral or expected.tone == 0:
        tone_ok = tone_pred == 0 or (dur <= 0.22 and tone_pred in (0, 3, 1))
        prosody_ok = dur <= 0.28
    elif expected.short:
        tone_ok = tone_pred == int(expected.tone) or tone_conf < 0.45
        # 入声短促主要由时长区分（合成短音节 ~0.16-0.24s，正常音节 >=0.28s）
        prosody_ok = dur <= 0.30
    else:
        tone_ok = tone_pred == int(expected.tone) or tone_conf < 0.40
        prosody_ok = dur >= 0.18

    reasons: list[str] = []
    if unreliable:
        reasons.append(f"ACOUSTIC_UNRELIABLE f0_conf={f0_conf:.2f} tone_conf={tone_conf:.2f}")
    if not tone_ok:
        reasons.append(f"TONE mismatch expected={expected.token} pred={tone_pred}")
    if not seg_ok:
        winner_tok = seg_mismatch_alt.token if seg_mismatch_alt else seg_best
        reasons.append(f"SEGMENT expected={expected.token} vs decoded-candidate={winner_tok} "
                       f"cos_exp={score_exp:.2f}")
    if not prosody_ok:
        if expected.neutral:
            reasons.append(f"NEUTRAL expected short but dur={dur:.2f}")
        elif expected.short:
            reasons.append(f"ENTERING not checked dur={dur:.2f}")
        else:
            reasons.append(f"DURATION abnormal dur={dur:.2f}")

    if unreliable and not any(r.startswith(("TONE", "SEGMENT", "NEUTRAL", "ENTERING", "DURATION"))
                               for r in reasons):
        # 仅可靠性不足、没有具体音段/声调证据 -> 不可判定而非不符
        return AcousticVerdict(pos, True, tone_pred, round(tone_conf, 3),
                               seg_best, round(score_exp, 3), bool(short_pred),
                               False, "acoustic_unreliable", 0.2,
                               {"pinyin": seg_best, "tone": tone_pred, "short": short_pred,
                                "token": f"{seg_best}{tone_pred if tone_pred is not None else '?'}"},
                               round(rmse_exp, 3), None, True)

    match = not reasons
    confidence = float(np.clip(0.45 * tone_conf + 0.35 * max(0, score_exp) +
                                0.20 * align.confidence, 0.0, 1.0))
    decoded = {"pinyin": seg_best, "tone": tone_pred, "short": short_pred,
               "token": f"{seg_best}{tone_pred if tone_pred is not None else '?'}"}
    reason = "; ".join(reasons) if reasons else "match"
    return AcousticVerdict(pos, True, tone_pred, round(tone_conf, 3),
                           seg_best, round(score_exp, 3), bool(short_pred),
                           match, reason, round(confidence, 3), decoded,
                           round(rmse_exp, 3), None, unreliable)


def reading_from_token(token: str) -> Reading:
    py, tone = parse_syllable(token)
    return Reading(py, tone, neutral=(tone == 0))
