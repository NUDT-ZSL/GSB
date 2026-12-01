from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .audio import write_wav
from .config import load_sample_config
from .util import ensure_dir, write_json


NOMINAL_BANDS_HZ: dict[str, tuple[float, float]] = {
    "alarm": (650.0, 1250.0),
    "voice": (250.0, 3600.0),
    "impact": (30.0, 650.0),
    "water": (400.0, 8000.0),
    "device_noise": (60.0, 1800.0),
}


def _smooth_band_mask(freqs: np.ndarray, low: float, high: float, edge_hz: float = 80.0) -> np.ndarray:
    mask = np.zeros_like(freqs, dtype=np.float64)
    inside = (freqs >= low) & (freqs <= high)
    mask[inside] = 1.0
    if edge_hz > 0:
        left = (freqs >= low - edge_hz) & (freqs < low)
        mask[left] = 0.5 * (1.0 + np.cos(np.pi * (freqs[left] - (low - edge_hz)) / edge_hz))
        right = (freqs > high) & (freqs <= high + edge_hz)
        mask[right] = 0.5 * (1.0 + np.cos(np.pi * (freqs[right] - high) / edge_hz))
    return mask


def _shaped_noise(n: int, sample_rate: int, rng: np.random.Generator,
                  bands: list[tuple[float, float, float]] | None = None,
                  tilt: float = 0.0) -> np.ndarray:
    spectrum = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    mask = np.zeros_like(freqs)
    if bands is None:
        bands = [(20.0, sample_rate / 2.0 - 100.0, 1.0)]
    for low, high, gain in bands:
        mask += gain * _smooth_band_mask(freqs, low, high)
    if tilt:
        mask *= (freqs + 80.0) ** (-tilt)
    return np.fft.irfft(spectrum * mask, n=n)


def _fade_envelope(n: int, sample_rate: int, fade_s: float = 0.025) -> np.ndarray:
    env = np.ones(n, dtype=np.float64)
    ramp = min(int(round(fade_s * sample_rate)), n // 2)
    if ramp > 0:
        env[:ramp] = np.linspace(0.0, 1.0, ramp)
        env[-ramp:] = np.linspace(1.0, 0.0, ramp)
    return env


def synthesize_water(n: int, sr: int, rng: np.random.Generator, params: dict[str, Any]) -> np.ndarray:
    high = float(params.get("high_hz", min(7800.0, sr / 2.0 - 200.0)))
    low = float(params.get("low_hz", 280.0))
    water = _shaped_noise(n, sr, rng, [(low, high, 1.0)], tilt=float(params.get("tilt", 0.05)))
    rumble = _shaped_noise(n, sr, rng, [(40.0, 220.0, 0.45)], tilt=0.0)
    signal = water + 0.35 * rumble
    t = np.arange(n) / sr
    modulation_hz = float(params.get("modulation_hz", 6.2))
    amplitude = 0.84 + 0.13 * np.sin(2.0 * np.pi * modulation_hz * t) + 0.035 * np.sin(2.0 * np.pi * 0.73 * t + rng.uniform(0, 6.28))
    return signal * amplitude * _fade_envelope(n, sr, 0.03)


def synthesize_impact(n: int, sr: int, rng: np.random.Generator, params: dict[str, Any]) -> np.ndarray:
    signal = np.zeros(n, dtype=np.float64)
    offsets = params.get("strike_offsets_s", [0.0, 0.38])
    if isinstance(offsets, (int, float)):
        offsets = [float(offsets)]
    base_frequency = float(params.get("frequency_hz", 118.0))
    for offset in offsets:
        onset = int(round(float(offset) * sr))
        duration = int(round(float(params.get("strike_duration_s", 0.24)) * sr))
        end = min(n, onset + duration)
        if onset >= n or end <= onset:
            continue
        length = end - onset
        t = np.arange(length) / sr
        frequency = base_frequency * float(rng.uniform(0.92, 1.08))
        phase = float(rng.uniform(0.0, 2.0 * np.pi))
        body = np.sin(2.0 * np.pi * frequency * t + phase) * np.exp(-t / 0.045)
        click = rng.standard_normal(length) * np.exp(-t / 0.007)
        metal_frequency = float(rng.uniform(1700.0, 2500.0))
        metal = 0.18 * np.sin(2.0 * np.pi * metal_frequency * t + phase) * np.exp(-t / 0.018)
        strike = body + 0.75 * click + metal
        signal[onset:end] += strike
    return signal * _fade_envelope(n, sr, 0.008)


def synthesize_alarm(n: int, sr: int, rng: np.random.Generator, params: dict[str, Any]) -> np.ndarray:
    t = np.arange(n) / sr
    frequency = float(params.get("frequency_hz", 920.0))
    phase0 = float(rng.uniform(0.0, 2.0 * np.pi))
    carrier = np.sin(2.0 * np.pi * frequency * t + phase0)
    carrier += 0.22 * np.sin(2.0 * np.pi * 2.0 * frequency * t + phase0 * 0.7)
    period = float(params.get("beep_period_s", 0.85))
    duty = float(params.get("duty", 0.52))
    phase = (t % period) / period
    gate = (phase < duty).astype(np.float64)
    edge = max(1, int(round(0.012 * sr)))
    gate = np.convolve(gate, np.ones(edge) / edge, mode="same")
    tremolo = 0.92 + 0.08 * np.sin(2.0 * np.pi * 7.0 * t)
    return carrier * gate * tremolo * _fade_envelope(n, sr, 0.02)


def synthesize_voice(n: int, sr: int, rng: np.random.Generator, params: dict[str, Any]) -> np.ndarray:
    t = np.arange(n) / sr
    syllable_count = int(params.get("syllable_count", 5))
    centers = np.linspace(0.22, max(0.24, n / sr - 0.22), syllable_count)
    centers += rng.uniform(-0.08, 0.08, size=syllable_count)
    widths = rng.uniform(0.10, 0.20, size=syllable_count)
    envelope = np.zeros(n)
    for center, width in zip(centers, widths):
        envelope += np.exp(-0.5 * ((t - center) / width) ** 2)
    envelope /= max(1.0, float(envelope.max()))

    f0_mean = float(params.get("f0_mean_hz", 126.0))
    f0 = f0_mean + 16.0 * np.sin(2.0 * np.pi * 0.31 * t + rng.uniform(0, 6.28))
    f0 += 5.0 * np.sin(2.0 * np.pi * 1.7 * t)
    phase = 2.0 * np.pi * np.cumsum(f0) / sr
    formants = params.get("formants_hz", [680.0, 1180.0, 2550.0])
    signal = np.zeros(n)
    for harmonic in range(1, 13):
        harmonic_frequency = f0_mean * harmonic
        formant_gain = 0.0
        for formant in formants:
            bandwidth = 110.0 + 0.08 * float(formant)
            formant_gain += np.exp(-0.5 * ((harmonic_frequency - float(formant)) / bandwidth) ** 2)
        gain = (0.18 + 0.82 * min(1.0, formant_gain)) / harmonic
        signal += gain * np.sin(harmonic * phase + rng.uniform(0.0, 2.0 * np.pi))
    aspiration = _shaped_noise(n, sr, rng, [(900.0, 5200.0, 0.16)])
    signal += aspiration * (0.25 + 0.75 * envelope)
    return signal * envelope * _fade_envelope(n, sr, 0.025)


def synthesize_device_noise(n: int, sr: int, rng: np.random.Generator, params: dict[str, Any]) -> np.ndarray:
    t = np.arange(n) / sr
    hum = np.sin(2.0 * np.pi * 58.0 * t + rng.uniform(0, 6.28))
    hum += 0.35 * np.sin(2.0 * np.pi * 116.0 * t)
    mechanical = _shaped_noise(n, sr, rng, [(80.0, 1700.0, 1.0)], tilt=0.12)
    slow = _shaped_noise(n, sr, rng, [(0.2, 3.5, 1.0)])
    slow = slow / (np.sqrt(np.mean(slow**2)) + 1e-12)
    irregular = np.clip(0.55 + 0.45 * slow, 0.15, 1.2)
    bursts = np.zeros(n)
    for center in np.linspace(0.4, n / sr - 0.4, 4):
        bursts += np.exp(-0.5 * ((t - center + rng.uniform(-0.15, 0.15)) / rng.uniform(0.12, 0.35)) ** 2)
    envelope = np.clip(0.45 + 0.35 * irregular + 0.35 * bursts, 0.05, 1.25)
    return (0.42 * hum + 0.9 * mechanical) * envelope * _fade_envelope(n, sr, 0.04)


def synthesize_event(event: dict[str, Any], n: int, sr: int, rng: np.random.Generator) -> np.ndarray:
    event_type = event["type"]
    params = event.get("params", {}) or {}
    if event_type == "water":
        return synthesize_water(n, sr, rng, params)
    if event_type == "impact":
        return synthesize_impact(n, sr, rng, params)
    if event_type == "alarm":
        return synthesize_alarm(n, sr, rng, params)
    if event_type == "voice":
        return synthesize_voice(n, sr, rng, params)
    if event_type == "device_noise":
        return synthesize_device_noise(n, sr, rng, params)
    raise ValueError(f"unknown synthesis type: {event_type}")


def make_ambient(n: int, sr: int, seed: int, ambient_cfg: dict[str, Any]) -> np.ndarray:
    rng = np.random.default_rng(seed + 9173)
    wind = _shaped_noise(n, sr, rng, [(40.0, 1200.0, 1.0)], tilt=0.28)
    t = np.arange(n) / sr
    wind *= 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.11 * t + 1.7)
    target_rms = 10.0 ** (float(ambient_cfg.get("level_db", -46.0)) / 20.0)
    current_rms = float(np.sqrt(np.mean(wind**2)))
    if current_rms > 0:
        wind *= target_rms / current_rms
    return wind


def _fractional_shift(signal: np.ndarray, shift_samples: float) -> np.ndarray:
    """Circular fractional delay; callers keep shifted material away from ends."""
    n = signal.shape[-1]
    spectrum = np.fft.rfft(signal, axis=-1)
    freqs = np.fft.rfftfreq(n, d=1.0)
    phase = np.exp(-2.0j * np.pi * freqs * shift_samples)
    return np.fft.irfft(spectrum * phase, n=n, axis=-1)


def _overlap_relation(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any] | None:
    start = max(first["start_s"], second["start_s"])
    end = min(first["end_s"], second["end_s"])
    duration = end - start
    if duration <= 0.05:
        return None
    low_a, high_a = NOMINAL_BANDS_HZ[first["source_kind"]]
    low_b, high_b = NOMINAL_BANDS_HZ[second["source_kind"]]
    band_overlap = max(0.0, min(high_a, high_b) - max(low_a, low_b))
    return {
        "event_a": first["truth_event_id"],
        "event_b": second["truth_event_id"],
        "overlap_start_s": round(start, 6),
        "overlap_end_s": round(end, 6),
        "overlap_duration_s": round(duration, 6),
        "nominal_band_overlap_hz": round(band_overlap, 2),
        "same_band_overlap": bool(band_overlap > 50.0),
    }


def generate_sample(config: dict[str, Any], output_dir: str | Path) -> dict[str, Any]:
    """Generate one deterministic WAV plus ground-truth annotation."""
    cfg = config if isinstance(config, dict) else load_sample_config(config)
    out = ensure_dir(output_dir)
    sr = int(cfg["sample_rate"])
    channels = int(cfg["channels"])
    duration = float(cfg["duration_s"])
    total_samples = int(round(duration * sr))
    seed = int(cfg["seed"])
    sound_speed = float(cfg.get("sound_speed_mps", 343.0))
    mics = cfg["mic_layout"]
    reference_id = cfg.get("reference_mic_id", mics[0]["id"])
    reference_index = next((i for i, mic in enumerate(mics) if mic["id"] == reference_id), 0)

    mix = np.zeros((channels, total_samples), dtype=np.float64)
    ambient = make_ambient(total_samples, sr, seed, cfg.get("ambient", {}) or {})
    mix += ambient[None, :]
    channel_noise_db = float((cfg.get("ambient", {}) or {}).get("channel_noise_db", -62.0))
    channel_noise_rms = 10.0 ** (channel_noise_db / 20.0)
    noise_rng = np.random.default_rng(seed + 424242)
    for channel in range(channels):
        noise = noise_rng.standard_normal(total_samples)
        noise_rms = float(np.sqrt(np.mean(noise**2)))
        mix[channel] += noise * (channel_noise_rms / max(noise_rms, 1e-12))

    truth_events: list[dict[str, Any]] = []
    event_records_for_overlap: list[dict[str, Any]] = []

    for event_index, event_cfg in enumerate(cfg["events"]):
        truth_id = f"TR-{event_index + 1:02d}-{event_cfg['id']}"
        start_sample = int(round(event_cfg["start_s"] * sr))
        end_sample = int(round(event_cfg["end_s"] * sr))
        event_length = max(1, end_sample - start_sample)
        event_rng = np.random.default_rng(seed * 1_000_003 + event_index * 97_137 + 17)
        source = synthesize_event(event_cfg, event_length, sr, event_rng)
        source_rms = float(np.sqrt(np.mean(source**2)))
        if source_rms > 0:
            source /= source_rms

        ambient_rms = float(np.sqrt(np.mean(ambient**2)))
        source_gain = ambient_rms * (10.0 ** (float(event_cfg["snr_db"]) / 20.0))
        source *= source_gain

        azimuth = float(event_cfg["azimuth_deg"])
        range_m = float(event_cfg["range_m"])
        source_x = range_m * np.cos(np.deg2rad(azimuth))
        source_y = range_m * np.sin(np.deg2rad(azimuth))
        source_z = float(event_cfg.get("source_z_m", 1.6))
        distances = [
            float(np.sqrt((source_x - mic["x"]) ** 2 + (source_y - mic["y"]) ** 2
                          + (source_z - mic["z"]) ** 2))
            for mic in mics
        ]
        reference_distance = distances[reference_index]
        mic_delay_s: dict[str, float] = {}
        for channel, mic in enumerate(mics):
            relative_delay_s = (distances[channel] - reference_distance) / sound_speed
            mic_delay_s[mic["id"]] = round(relative_delay_s, 9)
            track = np.zeros(total_samples, dtype=np.float64)
            insert_end = min(total_samples, start_sample + event_length)
            available = insert_end - start_sample
            track[start_sample:insert_end] = source[:available]
            shifted = _fractional_shift(track, relative_delay_s * sr)
            attenuation = reference_distance / max(distances[channel], 1e-6)
            mix[channel] += shifted * attenuation

        truth_type = "unknown" if event_cfg["type"] == "device_noise" else event_cfg["type"]
        record = {
            "truth_event_id": truth_id,
            "config_event_id": event_cfg["id"],
            "event_type": truth_type,
            "source_kind": event_cfg["type"],
            "start_s": float(event_cfg["start_s"]),
            "end_s": float(event_cfg["end_s"]),
            "start_sample": start_sample,
            "end_sample": end_sample,
            "duration_s": float(event_cfg["end_s"] - event_cfg["start_s"]),
            "azimuth_deg": azimuth,
            "azimuth_convention": cfg.get(
                "azimuth_convention", "atan2(y,x), counterclockwise from microphone array +x"
            ),
            "source_x_m": round(float(source_x), 6),
            "source_y_m": round(float(source_y), 6),
            "source_z_m": source_z,
            "source_range_m": range_m,
            "snr_db": float(event_cfg["snr_db"]),
            "mic_relative_delay_s": mic_delay_s,
            "planned_step_id": event_cfg.get("planned_step_id"),
            "expected_match": event_cfg.get("expected_match"),
            "params": event_cfg.get("params", {}) or {},
        }
        truth_events.append(record)
        event_records_for_overlap.append(record)

    overlaps: list[dict[str, Any]] = []
    for index_a in range(len(event_records_for_overlap)):
        for index_b in range(index_a + 1, len(event_records_for_overlap)):
            relation = _overlap_relation(event_records_for_overlap[index_a], event_records_for_overlap[index_b])
            if relation is not None:
                overlaps.append(relation)

    peak = float(np.max(np.abs(mix)))
    if peak > 0:
        mix *= 0.97 / peak
    recording_path = out / "recording.wav"
    write_wav(recording_path, mix, sr)

    annotation = {
        "schema": "fire-drill-ground-truth/v1",
        "sample_id": cfg.get("sample_id", Path(cfg.get("_config_path", "sample")).stem if isinstance(cfg.get("_config_path"), (str, Path)) else "generated_sample"),
        "generator_version": "1.0.0",
        "seed": seed,
        "sample_rate": sr,
        "channels": channels,
        "duration_s": duration,
        "total_samples": total_samples,
        "sound_speed_mps": sound_speed,
        "azimuth_convention": cfg.get(
            "azimuth_convention", "atan2(y,x), counterclockwise from microphone array +x"
        ),
        "reference_mic_id": mics[reference_index]["id"],
        "mic_layout": mics,
        "ambient": cfg.get("ambient", {}) or {},
        "events": truth_events,
        "overlaps": overlaps,
    }
    annotation_path = out / "ground_truth.json"
    write_json(annotation_path, annotation)

    import csv
    with (out / "ground_truth_events.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "truth_event_id", "config_event_id", "event_type", "start_s", "end_s",
            "start_sample", "end_sample", "duration_s", "azimuth_deg", "source_x_m",
            "source_y_m", "source_range_m", "snr_db", "planned_step_id", "expected_match",
        ])
        writer.writeheader()
        for event in truth_events:
            writer.writerow({key: event.get(key) for key in writer.fieldnames})
    with (out / "ground_truth_overlaps.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "event_a", "event_b", "overlap_start_s", "overlap_end_s",
            "overlap_duration_s", "nominal_band_overlap_hz", "same_band_overlap",
        ])
        writer.writeheader()
        writer.writerows(overlaps)

    return {"recording": recording_path, "ground_truth": annotation_path, "annotation": annotation}


def generate_from_config_file(config_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    cfg = load_sample_config(config_path)
    cfg["_config_path"] = str(Path(config_path).resolve())
    return generate_sample(cfg, output_dir)
