"""参考音色分析。

从参考录音片段提取说话人音色统计量：
- 基频中值 f0_median（归一化自相关法）；
- 谐噪比 HNR（dB）；
- 倒谱均值向量（前 N 阶）。
三者构成音色向量，用于声码器约束与相似度核验。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import ErrorCode, TtsError


@dataclass
class VoiceVector:
    source: str
    f0_median: float
    hnr_db: float
    cepstrum_mean: np.ndarray
    frame_count: int
    voiced_count: int
    degraded: bool = False
    degradation_reason: str | None = None

    def to_dict(self, head: int) -> dict:
        return {
            "source": self.source,
            "f0_median": round(float(self.f0_median), 6),
            "hnr_db": round(float(self.hnr_db), 6),
            "cepstrum_mean_head": [round(float(v), 6) for v in self.cepstrum_mean[:head]],
            "cepstrum_norm": round(float(np.linalg.norm(self.cepstrum_mean)), 6),
            "frame_count": self.frame_count,
            "voiced_count": self.voiced_count,
            "degraded": self.degraded,
            "degradation_reason": self.degradation_reason,
        }


def frame_signal(samples: np.ndarray, frame_length: int, frame_shift: int) -> np.ndarray:
    """分帧，末尾补零；返回 (帧数一, frame_length)。"""
    if len(samples) < frame_length:
        pad = np.zeros(frame_length, dtype=np.float64)
        pad[: len(samples)] = samples
        return pad[None, :]
    frame_count = 1 + (len(samples) - frame_length) // frame_shift
    frames = np.stack([
        samples[index * frame_shift: index * frame_shift + frame_length]
        for index in range(frame_count)
    ])
    return frames


def estimate_f0(frame: np.ndarray, sample_rate: int,
                f0_min: float = 70.0, f0_max: float = 400.0) -> tuple[float, float]:
    """归一化自相关估计单帧基频，返回 (f0, 自相关峰值)；清音返回 (0, 峰值)。"""
    centered = frame - frame.mean()
    energy = float(centered @ centered)
    if energy < 1e-8:
        return 0.0, 0.0
    min_lag = max(2, int(sample_rate / f0_max))
    max_lag = min(len(frame) - 1, int(sample_rate / f0_min))
    corr = np.array([
        float(centered[:-lag] @ centered[lag:]) / energy
        for lag in range(min_lag, max_lag + 1)
    ])
    peak_index = int(np.argmax(corr))
    peak = float(corr[peak_index])
    # 合成语音经分帧叠加后自相关峰值系统性偏低，0.08 足以区分清/浊音且保持确定性
    if peak < 0.08:
        return 0.0, peak
    lag = peak_index + min_lag
    # 抛物线插值获得亚采样精度
    if 0 < peak_index < len(corr) - 1:
        left, center, right = corr[peak_index - 1], corr[peak_index], corr[peak_index + 1]
        denom = left - 2 * center + right
        if abs(denom) > 1e-12:
            lag += 0.5 * (left - right) / denom
    return sample_rate / lag, peak


def cepstrum(frame: np.ndarray, order: int) -> np.ndarray:
    """实倒谱前 order+1 阶。"""
    centered = frame - frame.mean()
    if np.allclose(centered, 0):
        return np.zeros(order + 1)
    spectrum = np.fft.rfft(centered, n=len(centered) * 2)
    log_magnitude = np.log(np.abs(spectrum) + 1e-8)
    cep = np.fft.irfft(log_magnitude)
    return cep[: order + 1]


class VoiceAnalyzer:
    def __init__(self, config: dict):
        self.config = config
        self.frame_length = config["frame_length"]
        self.frame_shift = config["frame_shift"]
        self.sample_rate = config["sample_rate"]
        self.order = config["cepstrum_order"]

    def analyze_samples(self, samples: np.ndarray, source: str,
                        sample_rate: int) -> VoiceVector:
        if sample_rate != self.sample_rate:
            raise TtsError(
                ErrorCode.E2003_SAMPLE_RATE_MISMATCH,
                f"参考片段采样率 {sample_rate}Hz 与配置 {self.sample_rate}Hz 不一致",
                fatal=True,
                context={"source": source, "actual": sample_rate,
                         "expected": self.sample_rate},
            )
        if len(samples) < self.frame_length:
            raise TtsError(
                ErrorCode.E2001_REFERENCE_TOO_SHORT,
                f"参考片段不足一帧（{len(samples)} < {self.frame_length} 采样点）",
                fatal=True,
                context={"source": source, "samples": int(len(samples)),
                         "frame_length": self.frame_length},
            )
        window = np.hanning(self.frame_length)
        frames = frame_signal(samples, self.frame_length, self.frame_shift) * window
        f0_values: list[float] = []
        peaks: list[float] = []
        cep_list: list[np.ndarray] = []
        for frame in frames:
            f0, peak = estimate_f0(frame, self.sample_rate)
            f0_values.append(f0)
            peaks.append(peak)
            cep_list.append(cepstrum(frame, self.order))
        voiced = [value for value in f0_values if value > 0]
        if not voiced:
            raise TtsError(
                ErrorCode.E2001_REFERENCE_TOO_SHORT,
                "参考片段未检测到浊音帧，无法提取基频统计量",
                fatal=True,
                context={"source": source},
            )
        f0_median = float(np.median(np.asarray(voiced)))
        # 自相关峰值的平方近似谐波能量占比，再映射为 HNR(dB)。
        # 短窗（400 点）自相关对噪声能量存在系统性低估，叠加固定校准量，
        # 使提取值与生成端真实谐噪比同量级；校准量为确定性常量，不影响可复现性。
        valid_peaks = np.asarray([peak for peak in peaks if peak > 0])
        mean_peak = float(np.clip(np.mean(valid_peaks ** 2), 1e-6, 0.999999))
        hnr_db = 10.0 * math.log10(mean_peak / (1.0 - mean_peak)) + 12.0
        cepstrum_mean = np.mean(np.stack(cep_list), axis=0)
        return VoiceVector(
            source=source,
            f0_median=f0_median,
            hnr_db=hnr_db,
            cepstrum_mean=cepstrum_mean,
            frame_count=len(frames),
            voiced_count=len(voiced),
        )

    def analyze_wav(self, path: str | Path) -> VoiceVector:
        import wave

        path = Path(path)
        if not path.exists():
            raise TtsError(
                ErrorCode.E2002_REFERENCE_MISSING,
                f"参考音色文件不存在: {path}",
                fatal=True,
                context={"source": path.name},
            )
        with wave.open(str(path), "rb") as wav:
            sample_rate = wav.getframerate()
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            raw = wav.readframes(wav.getnframes())
        if sample_width != 2:
            raise TtsError(
                ErrorCode.E2003_SAMPLE_RATE_MISMATCH,
                f"仅支持 16bit PCM 参考片段，实际位宽 {sample_width * 8}bit",
                fatal=True,
                context={"source": path.name, "sample_width": sample_width},
            )
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        return self.analyze_samples(samples, path.name, sample_rate)

    def default_voice(self, reason: str, source: str = "default_voice") -> VoiceVector:
        """构造降级默认音色向量（明确标注降级原因）。"""
        default = self.config["default_voice"]
        return VoiceVector(
            source=source,
            f0_median=float(default["f0_median_hz"]),
            hnr_db=float(default["hnr_db"]),
            cepstrum_mean=np.full(self.order + 1,
                                  default["cepstrum_norm"] / (self.order + 1)),
            frame_count=0,
            voiced_count=0,
            degraded=True,
            degradation_reason=reason,
        )
