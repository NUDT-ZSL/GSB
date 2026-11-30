from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest


SAMPLE_RATE = 8000
SPEAKER_A = (600.0, 1100.0, 2500.0)
SPEAKER_B = (850.0, 1500.0, 2900.0)


def speech_signal(
    *,
    f0: float = 110.0,
    formants: tuple[float, float, float] = SPEAKER_A,
    duration: float = 4.0,
    seed: int = 0,
    channel: str = "clean",
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    sample_count = int(duration * SAMPLE_RATE)
    time = np.arange(sample_count) / SAMPLE_RATE
    envelope = 0.35 + 0.65 * (
        0.5 + 0.5 * np.sin(2 * np.pi * (3.1 + 0.02 * seed) * time)
    )
    signal = np.zeros(sample_count, dtype=np.float64)
    for harmonic in range(1, int(SAMPLE_RATE / 2 / f0)):
        frequency = harmonic * f0
        weight = sum(
            np.exp(-0.5 * ((frequency - formant) / (90 + 40 * index)) ** 2)
            for index, formant in enumerate(formants)
        )
        signal += (weight + 0.03) * np.sin(
            2 * np.pi * frequency * time + 0.17 * harmonic + 0.3 * seed
        )
    signal *= envelope
    signal[: int(0.4 * SAMPLE_RATE)] = 0.0
    signal[-int(0.3 * SAMPLE_RATE) :] = 0.0
    signal += rng.normal(0.0, 0.002, sample_count)
    if channel == "mobile":
        signal = np.convolve(signal, [0.7, 0.2, -0.1, 0.05], mode="same")
        signal = np.convolve(
            signal, np.exp(-np.arange(12) / 4.0), mode="same"
        )[:sample_count]
    elif channel == "video":
        signal = np.convolve(
            signal, np.exp(-np.arange(6) / 2.0), mode="same"
        )[:sample_count]
    signal /= max(1e-12, float(np.max(np.abs(signal))))
    return signal * 0.75


def write_wav(path: Path, signal: np.ndarray) -> Path:
    pcm = np.clip(signal * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())
    return path


@pytest.fixture
def wav_dir(tmp_path: Path) -> Path:
    return tmp_path / "wav"


@pytest.fixture
def make_wav(wav_dir: Path):
    wav_dir.mkdir(parents=True, exist_ok=True)

    def factory(
        name: str,
        *,
        speaker: str = "A",
        channel: str = "clean",
        seed: int = 0,
        duration: float = 4.0,
    ) -> Path:
        formants = SPEAKER_A if speaker == "A" else SPEAKER_B
        f0 = 110.0 if speaker == "A" else 190.0
        return write_wav(
            wav_dir / f"{name}.wav",
            speech_signal(
                f0=f0,
                formants=formants,
                seed=seed,
                channel=channel,
                duration=duration,
            ),
        )

    return factory
