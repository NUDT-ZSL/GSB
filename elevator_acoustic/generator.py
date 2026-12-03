"""Deterministic synthetic elevator recording generator."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import soundfile as sf

from .defaults import NOISE_TIERS


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def _scale_rms(x: np.ndarray, target: float) -> np.ndarray:
    current = _rms(x)
    if current <= 0:
        return x
    return x * (target / current)


def _smooth_fade(length: int, sample_rate: int, fade_seconds: float) -> np.ndarray:
    fade = min(int(fade_seconds * sample_rate), max(1, length // 2))
    envelope = np.ones(length, dtype=np.float64)
    if fade > 0:
        phase = (np.arange(fade, dtype=np.float64) + 0.5) / fade
        ramp = 0.5 - 0.5 * np.cos(np.pi * phase)
        envelope[:fade] = ramp
        envelope[-fade:] = ramp[::-1]
    return envelope


def _phase_from_frequency(frequency: np.ndarray, sample_rate: int) -> np.ndarray:
    return 2.0 * np.pi * np.cumsum(frequency, dtype=np.float64) / sample_rate


def _noise_component(seed: int, sample_rate: int, sample_count: int, tier: str) -> np.ndarray:
    info = NOISE_TIERS[tier]
    rng = np.random.default_rng(np.random.SeedSequence([seed, 0xA17E5, list(NOISE_TIERS).index(tier)]))
    white = rng.standard_normal(sample_count)
    spectrum = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(sample_count, d=1.0 / sample_rate)
    pink_shape = 1.0 / np.sqrt(np.maximum(freqs, 20.0))
    wind = np.fft.irfft(spectrum * pink_shape, n=sample_count)
    wind -= np.mean(wind)
    wind = _scale_rms(wind, 1.0)

    gust_rng = np.random.default_rng(np.random.SeedSequence([seed, 0x6A5A, list(NOISE_TIERS).index(tier)]))
    knots = 9
    knot_values = gust_rng.uniform(-1.0, 1.0, knots)
    knot_positions = np.linspace(0.0, sample_count - 1.0, knots)
    gust = np.interp(np.arange(sample_count, dtype=np.float64), knot_positions, knot_values)
    kernel_size = max(9, int(0.45 * sample_rate) | 1)
    kernel = np.hanning(kernel_size)
    kernel /= kernel.sum()
    padded = np.pad(gust, (kernel_size // 2, kernel_size // 2), mode="reflect")
    gust = np.convolve(padded, kernel, mode="valid")[:sample_count]
    gust_std = float(np.std(gust))
    if gust_std > 0:
        gust /= gust_std
    gust = np.clip(1.0 + info["gust"] * gust, 0.25, 1.75)
    wind *= gust
    return _scale_rms(wind, info["rms"]).astype(np.float64, copy=False)


def _start_stop(event: dict, sample_rate: int, rng: np.random.Generator) -> np.ndarray:
    length = int(event["end_sample"]) - int(event["start_sample"])
    t = np.arange(length, dtype=np.float64) / sample_rate
    base = float(event["base_frequency_hz"])
    ramp = _smooth_fade(length, sample_rate, min(0.28, length / sample_rate / 3.0))
    speed = 1.0 + 0.16 * np.sin(np.pi * t / max(t[-1] if len(t) else 1.0, 1e-6))
    phase = _phase_from_frequency(base * speed, sample_rate)
    signal = (
        0.72 * np.sin(phase)
        + 0.24 * np.sin(1.92 * phase + 0.37)
        + 0.10 * np.sin(2.81 * phase + 1.10)
    )
    signal *= ramp
    mechanical = rng.standard_normal(length)
    smooth = max(3, int(sample_rate * 0.012) | 1)
    kernel = np.hanning(smooth)
    kernel /= kernel.sum()
    mechanical = np.convolve(mechanical, kernel, mode="same")
    signal += 0.10 * _scale_rms(mechanical, _rms(signal))
    return signal


def _door_chime(event: dict, sample_rate: int) -> np.ndarray:
    length = int(event["end_sample"]) - int(event["start_sample"])
    duration = length / sample_rate
    base = float(event["base_frequency_hz"])
    period = max(float(event["rhythm_period_s"]), 0.12)
    result = np.zeros(length, dtype=np.float64)
    pulse_positions = np.arange(0.0, max(duration - 0.09, 0.0) + 1e-9, period)
    if len(pulse_positions) == 0:
        pulse_positions = np.array([0.0])
    for index, offset in enumerate(pulse_positions):
        start = int(offset * sample_rate)
        if start >= length:
            continue
        pulse_len = min(int(0.18 * sample_rate), length - start)
        local_t = np.arange(pulse_len, dtype=np.float64) / sample_rate
        decay = np.exp(-local_t / 0.055)
        attack = 1.0 - np.exp(-local_t / 0.0035)
        tone = (
            np.sin(2.0 * np.pi * base * local_t)
            + 0.30 * np.sin(2.0 * np.pi * (base * 1.50) * local_t + index * 0.21)
            + 0.12 * np.sin(2.0 * np.pi * (base * 2.05) * local_t + 0.8)
        )
        result[start : start + pulse_len] += tone * decay * attack
    return result


def _motor_whine(event: dict, sample_rate: int) -> np.ndarray:
    length = int(event["end_sample"]) - int(event["start_sample"])
    t = np.arange(length, dtype=np.float64) / sample_rate
    base = float(event["base_frequency_hz"])
    vibrato_hz = 0.22
    instantaneous = base * (1.0 + 0.0018 * np.sin(2.0 * np.pi * vibrato_hz * t))
    phase = _phase_from_frequency(instantaneous, sample_rate)
    signal = np.zeros(length, dtype=np.float64)
    for harmonic, weight, phase_offset in (
        (1.0, 0.66, 0.0),
        (2.0, 0.22, 0.52),
        (3.0, 0.09, 1.04),
        (4.0, 0.04, 1.71),
    ):
        signal += weight * np.sin(harmonic * phase + phase_offset)
    amplitude = 1.0 + 0.025 * np.sin(2.0 * np.pi * 0.73 * t)
    signal *= amplitude
    return signal


def _impact(event: dict, sample_rate: int, rng: np.random.Generator) -> np.ndarray:
    length = int(event["end_sample"]) - int(event["start_sample"])
    duration = length / sample_rate
    base = float(event["base_frequency_hz"])
    period = max(float(event["rhythm_period_s"]), 0.10)
    result = np.zeros(length, dtype=np.float64)
    pulse_positions = np.arange(0.0, max(duration - 0.04, 0.0) + 1e-9, period)
    if len(pulse_positions) == 0:
        pulse_positions = np.array([0.0])
    for index, offset in enumerate(pulse_positions):
        start = int(offset * sample_rate)
        if start >= length:
            continue
        pulse_len = min(int(0.115 * sample_rate), length - start)
        local_t = np.arange(pulse_len, dtype=np.float64) / sample_rate
        decay = np.exp(-local_t / (0.025 + 0.004 * (index % 3)))
        resonances = (
            (0.72 * base, 1.00, 0.0),
            (1.13 * base, 0.48, 1.21),
            (1.67 * base, 0.27, 2.06),
        )
        pulse = np.zeros(pulse_len, dtype=np.float64)
        for frequency, weight, phase_offset in resonances:
            pulse += weight * np.sin(2.0 * np.pi * frequency * local_t + phase_offset)
        click = rng.standard_normal(pulse_len)
        click *= np.exp(-local_t / 0.0045)
        pulse += 0.11 * click
        pulse *= decay
        result[start : start + pulse_len] += pulse
    return result


def _make_event_signal(event: dict, sample_rate: int, rng: np.random.Generator) -> np.ndarray:
    kind = event["event_type"]
    if kind == "start_stop":
        return _start_stop(event, sample_rate, rng)
    if kind == "door_chime":
        return _door_chime(event, sample_rate)
    if kind == "motor_whine":
        return _motor_whine(event, sample_rate)
    if kind == "impact":
        return _impact(event, sample_rate, rng)
    raise AssertionError(kind)


def generate_scene(config: dict, noise_tier: str | None = None) -> tuple[np.ndarray, dict]:
    """Return float audio in [-1, 1] and truth metadata without writing files."""

    tier = noise_tier or config["noise_tier"]
    sample_rate = int(config["sample_rate"])
    sample_count = int(config["duration_samples"])
    seed = int(config["seed"])
    noise = _noise_component(seed, sample_rate, sample_count, tier)
    noise_rms = _rms(noise)
    audio = noise.copy()
    truth_events = []
    for index, event in enumerate(config["events"]):
        start = int(event["start_sample"])
        end = int(event["end_sample"])
        local_rng = np.random.default_rng(
            np.random.SeedSequence([seed, 0xAEE, index, list(NOISE_TIERS).index(tier)])
        )
        signal = _make_event_signal(event, sample_rate, local_rng)
        target_rms = noise_rms * (10.0 ** (float(event["snr_db"]) / 20.0))
        signal = _scale_rms(signal, target_rms)
        audio[start:end] += signal
        truth_events.append(
            {
                "event_id": f"truth_{index + 1:03d}",
                "event_type": event["event_type"],
                "modulation_type": event["modulation_type"],
                "start_sample": start,
                "end_sample": end,
                "start_seconds": round(start / sample_rate, 6),
                "end_seconds": round(end / sample_rate, 6),
                "base_frequency_hz": float(event["base_frequency_hz"]),
                "rhythm_period_s": float(event["rhythm_period_s"]),
                "snr_db": float(event["snr_db"]),
            }
        )
    peak = float(np.max(np.abs(audio))) if sample_count else 0.0
    if peak > 0.98:
        audio *= 0.98 / peak
    truth = {
        "version": 1,
        "seed": seed,
        "sample_rate": sample_rate,
        "duration_samples": sample_count,
        "noise_tier": tier,
        "noise": {
            "description": NOISE_TIERS[tier]["description"],
            "input_rms": round(noise_rms, 9),
            "gust_depth": NOISE_TIERS[tier]["gust"],
        },
        "events": sorted(truth_events, key=lambda item: (item["start_sample"], item["event_id"])),
    }
    return audio.astype(np.float64, copy=False), truth


def write_wav(path: Path, audio: np.ndarray, sample_rate: int) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = np.rint(pcm * 32767.0).astype(np.int16)
    sf.write(path, pcm, sample_rate, format="WAV", subtype="PCM_16")
    payload = path.read_bytes()
    return {
        "path": str(path),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "subtype": "PCM_16",
    }


def write_truth_json(path: Path, truth: dict) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(truth, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
