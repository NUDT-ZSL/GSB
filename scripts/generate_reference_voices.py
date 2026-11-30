"""生成三个班次的确定性参考音色片段（本地可复现，替代真实录音样本）。

每个片段由固定种子驱动，包含不同基频中值与谐噪比的谐波+噪声信号，
保证 VoiceAnalyzer 能提取到稳定的 f0/HNR/倒谱统计量。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def generate(shift: str, f0: float, hnr_db: float, sample_rate: int,
             duration_s: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + hash(shift) % 1000)
    length = int(sample_rate * duration_s)
    t = np.arange(length) / sample_rate
    hnr_linear = 10.0 ** (hnr_db / 10.0)
    harmonic_gain = np.sqrt(hnr_linear / (hnr_linear + 1.0))
    noise_gain = np.sqrt(1.0 / (hnr_linear + 1.0))
    phase = rng.uniform(0, 2 * np.pi)
    harmonic = np.zeros(length)
    for harmonic_index in range(1, int(sample_rate / 2 / f0)):
        harmonic += np.sin(
            2 * np.pi * f0 * harmonic_index * t + phase * harmonic_index
        ) / harmonic_index
    harmonic /= np.max(np.abs(harmonic))
    # 轻微基频抖动，模拟自然说话人但保持统计稳定
    vibrato = 1.0 + 0.005 * np.sin(2 * np.pi * 4.5 * t)
    signal = harmonic_gain * harmonic * vibrato + noise_gain * rng.standard_normal(length)
    return (signal / np.max(np.abs(signal)) * 0.85 * 32767).astype(np.int16)


def main() -> None:
    config = json.loads((ROOT / "config/tts_config.json").read_text("utf-8"))
    out_dir = ROOT / "data/voices"
    out_dir.mkdir(parents=True, exist_ok=True)
    profiles = {
        "day": (165.0, 8.0),
        "swing": (148.0, 6.5),
        "night": (132.0, 5.0),
    }
    import wave
    for shift, (f0, hnr) in profiles.items():
        pcm = generate(shift, f0, hnr, config["sample_rate"], 1.2,
                       config["random_seed"])
        path = out_dir / f"{shift}.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(config["sample_rate"])
            wav.writeframes(pcm.tobytes())
        print(f"wrote {path} ({len(pcm)} samples, f0={f0}Hz, HNR={hnr}dB)")


if __name__ == "__main__":
    main()
