"""确定性的 16 kHz 单声道“合成朗读”渲染器。

这是题库自带的合成器：用基频调值轮廓驱动谐波源，并用韵母共振峰包络 shaping
频谱，使每个字的实际朗读读音（声调、韵母、轻声/入声短促特征）都能被
``acoustic.py`` 的轻量信号分析恢复。所有随机量来自传入的 ``np.random.Generator``，
同一 seed 逐字节可复现。题库刻意在部分字位注入“读回原调/默认读音/拖长入声”等
缺陷，录音真值（timeline_truth）记录渲染时实际使用的读音。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from .phonology import SR, Reading, contour_f0, formants_for_syllable, initial_class


@dataclass
class RenderToken:
    pos: int
    reading: Reading
    duration: float
    rhyme: bool = False
    defect: Optional[str] = None
    masked: bool = False


def _harmonic_syllable(reading: Reading, dur: float, rng: np.random.Generator,
                       f0_scale: float) -> np.ndarray:
    n = max(16, int(round(dur * SR)))
    tone = 0 if reading.neutral else int(reading.tone)
    f0 = contour_f0(tone, n, rng=rng, f0_scale=f0_scale)
    f0_mean = float(np.clip(f0.mean(), 80.0, 320.0))
    phase = 2.0 * np.pi * np.cumsum(f0) / SR

    f1, f2, f3, nasal = formants_for_syllable(reading.pinyin)
    harmonics = min(18, max(8, int(4200.0 / f0_mean)))
    sig = np.zeros(n, dtype=np.float64)
    freqs = np.arange(1, harmonics + 1) * f0_mean
    tilt = (freqs / 700.0) ** (-0.85)
    envelope = tilt.copy()
    for f_formant, width, gain in ((f1, 95.0, 1.15), (f2, 120.0, 0.85), (f3, 170.0, 0.4)):
        envelope += gain * np.exp(-((freqs - f_formant) / width) ** 2)
    if nasal:
        envelope += 0.5 * np.exp(-((freqs - 260.0) / 80.0) ** 2)
    envelope /= max(envelope.max(), 1e-9)
    for k in range(1, harmonics + 1):
        amp = float(envelope[k - 1]) * (0.55 / k ** 0.35)
        sig += amp * np.sin(k * phase)

    # 声母声学起始（简化但可被谱分析观察到）
    iclass = initial_class(reading.pinyin)
    onset_n = min(n // 3, int(0.09 * SR))
    if onset_n > 8:
        noise = rng.normal(0.0, 1.0, size=onset_n)
        env = np.exp(-np.linspace(0, 3.2, onset_n))
        if iclass == "fricative_affricate":
            noise = np.diff(noise, prepend=noise[0])  # 强调高频
            amp = 0.16
        elif iclass == "stop":
            noise = noise * env
            amp = 0.22
        elif iclass == "nasal":
            noise = np.convolve(noise, np.ones(8) / 8, mode="same")
            amp = 0.10
        else:
            amp = 0.0
        if amp:
            sig[:onset_n] += amp * noise * env * np.max(np.abs(sig)) + 0.0

    # 幅度包络：起音 + 收束；轻声/入声短促且戛然而止
    attack = max(2, int(0.008 * SR))
    env = np.ones(n)
    env[:attack] = np.linspace(0.0, 1.0, attack)
    if reading.short or reading.neutral or tone == 0:
        rel = max(2, int(0.012 * SR))
        env[-rel:] *= np.linspace(1.0, 0.15, rel)
    else:
        rel = max(8, int(0.05 * SR))
        env[-rel:] *= np.linspace(1.0, 0.0, rel) ** 1.2
    sig *= env
    peak = float(np.max(np.abs(sig))) or 1.0
    sig = sig / peak * 0.82 * rng.uniform(0.94, 1.0)
    return sig.astype(np.float32)


def _silence(seconds: float, rng: np.random.Generator, bed: float = 0.0) -> np.ndarray:
    n = max(1, int(round(seconds * SR)))
    if bed:
        return (rng.normal(0.0, bed, size=n)).astype(np.float32)
    return np.zeros(n, dtype=np.float32)


def synthesize_entry(tokens: list[RenderToken], pause_after: set[int],
                     boundary: Optional[str], rng: np.random.Generator,
                     rate: float = 1.0) -> tuple[np.ndarray, list[dict]]:
    """渲染整条录音，返回 (float32 波形, 逐字时间轴真值)。"""
    pieces: list[np.ndarray] = []
    timeline: list[dict] = []
    cursor = 0.0
    lead = float(rng.uniform(0.35, 0.8))
    pieces.append(_silence(lead, rng, bed=0.0035))
    cursor += lead

    for tok in tokens:
        dur = tok.duration * rate
        syll = _harmonic_syllable(tok.reading, dur, rng,
                                  f0_scale=float(rng.uniform(0.96, 1.04)))
        if tok.masked:
            # 把宽带噪声掩蔽叠加到该字音段内部，破坏基频与谱结构
            bn = len(syll)
            burst = rng.normal(0.0, 1.0, size=bn)
            burst = np.diff(burst, prepend=burst[0])
            env = np.exp(-np.linspace(0, 1.6, bn))
            burst = burst * env
            burst = burst / (np.max(np.abs(burst)) or 1.0) * 0.6
            syll = (syll * 0.35 + burst.astype(np.float32) * 0.9).astype(np.float32)
        start = cursor
        pieces.append(syll)
        end = cursor + len(syll) / SR
        timeline.append({
            "pos": tok.pos,
            "char": "",
            "start": round(start, 6), "end": round(end, 6),
            "voiced_start": round(start + 0.01, 6),
            "voiced_end": round(max(start + 0.02, end - 0.02), 6),
            "reading": tok.reading.to_dict(),
            "defect": tok.defect,
            "masked": bool(tok.masked),
        })
        cursor = end
        if tok.pos in pause_after:
            gap = float(rng.uniform(0.28, 0.55))
        elif boundary == "no_pause_marker":
            gap = float(rng.uniform(0.035, 0.06))
        elif boundary == "all_monosyllabic":
            gap = float(rng.uniform(0.05, 0.09))
        else:
            gap = float(rng.uniform(0.06, 0.13))
        pieces.append(_silence(gap, rng, bed=0.0035))
        cursor += gap

    # 题面规定单条录音 5–60 秒：所有条目用尾静音补足到至少 5.1 秒
    trail = float(rng.uniform(0.5, 1.0))
    if cursor + trail < 5.1:
        trail += 5.1 - cursor - trail + float(rng.uniform(0.0, 0.3))
    pieces.append(_silence(trail, rng, bed=0.0035))
    audio = np.concatenate(pieces).astype(np.float32)
    # 整轨低电平噪声床已在静音段加入；再叠一层极轻环境噪声保证非绝对静默
    audio += rng.normal(0.0, 0.0012, size=audio.shape[0]).astype(np.float32)
    peak = float(np.max(np.abs(audio))) or 1.0
    if peak > 0.98:
        audio *= 0.98 / peak
    return audio, timeline
