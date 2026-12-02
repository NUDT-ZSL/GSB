"""固定种子确定性讲解语音生成器。

合成单声道 PCM, 同时内嵌:
- 逐词真值起止采样点 (word truth)
- 逐采样原始基频轨迹 f0_track, 非浊音位置为 0
同一种子重跑结果逐采样一致, 供伸缩与对齐核验作为独立依据。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import numpy as np


@dataclass(frozen=True)
class WordSpec:
    text: str
    kind: str          # voiced / short_voiced / unvoiced
    duration_s: float
    f0_base: float


@dataclass
class WordTruth:
    index: int
    text: str
    kind: str
    start: int         # 闭区间起点 (采样点)
    end: int           # 开区间终点 (采样点)
    f0_mean: float     # 浊音段平均基频 Hz, 清音为 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GeneratedClip:
    sample_rate: int
    pcm: np.ndarray                 # float64 单声道
    words: list[WordTruth]
    f0_track: np.ndarray            # 逐采样基频, 非浊音为 0
    rng_seed: int


def default_word_specs() -> list[WordSpec]:
    """含长元音术语词、短促词与停顿的窑炉讲解脚本。"""
    return [
        WordSpec("蓄热室温度", "voiced", 0.90, 118.0),
        WordSpec("熔化部池底", "voiced", 0.80, 146.0),
        WordSpec("检查", "short_voiced", 0.28, 172.0),
        WordSpec("的", "unvoiced", 0.18, 0.0),
        WordSpec("巡检路线", "voiced", 0.55, 132.0),
        WordSpec("碹顶", "short_voiced", 0.24, 185.0),
        WordSpec("冷却风", "voiced", 0.48, 124.0),
        WordSpec("蓄热室", "voiced", 0.50, 138.0),
    ]


def _pause_sequence(n: int) -> list[float]:
    """确定性停顿序列 (秒), 不含随机量。"""
    base = np.array([0.22, 0.16, 0.12, 0.26, 0.18, 0.14, 0.24])
    return [float(base[i % base.size]) for i in range(n - 1)]


def _envelope(n: int, attack: int, release: int) -> np.ndarray:
    env = np.ones(n, dtype=np.float64)
    if attack > 0:
        env[:attack] = 0.5 - 0.5 * np.cos(np.linspace(0.0, np.pi, attack, endpoint=False))
    if release > 0:
        env[-release:] = 0.5 + 0.5 * np.cos(np.linspace(0.0, np.pi, release, endpoint=False))
    return env


def _voiced_source(n: int, sr: int, f0_base: float, rng: np.random.Generator) -> np.ndarray:
    """谐波叠加浊音源, 基频含确定性漂移与颤音, 相位逐采样连续。"""
    t = np.arange(n, dtype=np.float64) / sr
    # 线性漂移 + 4.5Hz 颤音
    drift = 7.0 * (t / max(t[-1], 1e-6) - 0.5)
    f0 = f0_base + drift + 4.0 * np.sin(2.0 * np.pi * 4.5 * t)
    phase = 2.0 * np.pi * np.cumsum(f0) / sr
    out = np.zeros(n, dtype=np.float64)
    n_harm = max(2, int(sr / 2.0 / f0_base) - 1)
    for h in range(1, n_harm + 1):
        hf = h * f0_base
        # 双共振峰着色 + 高频自然衰减
        amp = (
            np.exp(-0.30 * h)
            + 0.60 * np.exp(-((hf - 800.0) ** 2) / (2.0 * 150.0**2))
            + 0.35 * np.exp(-((hf - 2300.0) ** 2) / (2.0 * 250.0**2))
        )
        out += amp * np.sin(h * phase + 0.7 * h)
    out /= max(np.max(np.abs(out)), 1e-9)
    # 轻微周期抖动, 来自固定种子 rng
    jitter = 1.0 + 0.004 * rng.standard_normal(n)
    return out * jitter, f0


def _unvoiced_source(n: int, rng: np.random.Generator) -> np.ndarray:
    """清音噪声源, 一阶差分白化后乘包络。"""
    noise = rng.standard_normal(n + 1)
    white = np.diff(noise)
    white /= max(np.max(np.abs(white)), 1e-9)
    return 0.7 * white


def generate_clip(seed: int = 20261203,
                  specs: list[WordSpec] | None = None,
                  sample_rate: int = 16000) -> GeneratedClip:
    """生成确定性讲解语音、逐词真值与逐采样基频轨迹。"""
    rng = np.random.default_rng(seed)
    specs = specs or default_word_specs()
    pauses = _pause_sequence(len(specs))

    total = sum(int(round(s.duration_s * sample_rate)) for s in specs)
    total += sum(int(round(p * sample_rate)) for p in pauses)
    pcm = np.zeros(total, dtype=np.float64)
    f0_track = np.zeros(total, dtype=np.float64)
    words: list[WordTruth] = []

    cursor = 0
    for idx, spec in enumerate(specs):
        n = int(round(spec.duration_s * sample_rate))
        start, end = cursor, cursor + n
        attack = min(int(0.02 * sample_rate), n // 4)
        release = min(int(0.03 * sample_rate), n // 4)
        env = _envelope(n, attack, release)
        word_f0_mean = 0.0

        if spec.kind == "unvoiced":
            pcm[start:end] = 0.55 * env * _unvoiced_source(n, rng)
        else:
            if spec.kind == "short_voiced":
                split = int(n * 0.45)
                pcm[start:start + split] = (
                    0.5 * env[:split] * _unvoiced_safe(split, rng)
                )
                voiced_n = n - split
                voiced, f0 = _voiced_source(voiced_n, sample_rate, spec.f0_base, rng)
                pcm[start + split:end] = env[split:] * voiced
                f0_track[start + split:end] = f0
                word_f0_mean = float(np.mean(f0))
            else:
                voiced, f0 = _voiced_source(n, sample_rate, spec.f0_base, rng)
                pcm[start:end] = env * voiced
                f0_track[start:end] = f0
                word_f0_mean = float(np.mean(f0))

        words.append(WordTruth(idx, spec.text, spec.kind, start, end, word_f0_mean))
        cursor = end
        if idx < len(pauses):
            cursor += int(round(pauses[idx] * sample_rate))

    # 固定低电平本底噪声, 同样由种子 rng 产出
    pcm += 0.005 * rng.standard_normal(total)
    peak = float(np.max(np.abs(pcm)))
    if peak > 0:
        pcm = pcm / peak * 0.9
    return GeneratedClip(sample_rate, pcm, words, f0_track, seed)


def _unvoiced_safe(n: int, rng: np.random.Generator) -> np.ndarray:
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    return _unvoiced_source(n, rng)


def default_segments(clip: GeneratedClip) -> list[dict]:
    """基于生成样本切出演示段, 覆盖压缩、拉长与词级超限场景。"""
    w = clip.words
    sr = clip.sample_rate

    def span(a: int, b: int) -> tuple[int, int]:
        return w[a].start, w[b].end

    s1_a, s1_b = span(0, 1)
    s2_a, s2_b = span(2, 4)
    s3_a, s3_b = span(4, 6)
    s4_a, s4_b = span(6, 7)
    segs = [
        {
            "seg_id": "S1",
            "start": s1_a,
            "end": s1_b,
            "target_duration_s": (s1_b - s1_a) / sr * 0.72,  # 段级压缩
        },
        {
            "seg_id": "S2",
            "start": s2_a,
            "end": s2_b,
            "target_duration_s": (s2_b - s2_a) / sr * 1.35,  # 段级拉长
        },
        {
            "seg_id": "S3",
            "start": s3_a,
            "end": s3_b,
            "target_duration_s": (s3_b - s3_a) / sr * 0.9,
            "word_targets": {
                # 要求把该词压到原长 0.42 倍, 越过 0.5 下界
                "碹顶": (w[5].end - w[5].start) / sr * 0.42,
            },
        },
        {
            "seg_id": "S4",
            "start": s4_a,
            "end": s4_b,
            "target_duration_s": (s4_b - s4_a) / sr * 2.35,  # 越过 2.0 上界
        },
        {
            "seg_id": "S5",
            "start": 0,
            "end": len(clip.pcm),
            "target_duration_s": len(clip.pcm) / sr * 1.0,  # 恒等伸缩
        },
    ]
    return segs
