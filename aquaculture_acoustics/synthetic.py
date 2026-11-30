from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .audio_io import write_wav


@dataclass(frozen=True)
class SyntheticEvent:
    event_id: str
    start_s: float
    end_s: float
    amplitude: float
    channels: tuple[str, ...]
    kind: str = "feeding"


def _spectral_noise(
    rng: np.random.Generator,
    length: int,
    sample_rate: int,
    low_hz: float,
    high_hz: float,
) -> np.ndarray:
    noise = rng.normal(size=length)
    spectrum = np.fft.rfft(noise)
    frequencies = np.fft.rfftfreq(length, d=1.0 / sample_rate)
    edge = max(1.0, (high_hz - low_hz) * 0.08)
    rising = np.clip((frequencies - low_hz) / edge, 0.0, 1.0)
    falling = np.clip((high_hz - frequencies) / edge, 0.0, 1.0)
    shaped = spectrum * rising * falling
    signal = np.fft.irfft(shaped, n=length)
    return signal / max(float(np.sqrt(np.mean(signal * signal))), 1e-12)


def _smooth_envelope(
    length: int,
    sample_rate: int,
    start_s: float,
    end_s: float,
    ramp_s: float = 0.06,
) -> np.ndarray:
    envelope = np.zeros(length, dtype=np.float64)
    start = max(0, int(round(start_s * sample_rate)))
    end = min(length, int(round(end_s * sample_rate)))
    if end <= start:
        return envelope
    envelope[start:end] = 1.0
    ramp = max(1, int(round(ramp_s * sample_rate)))
    ramp = min(ramp, end - start)
    envelope[start : start + ramp] *= np.linspace(0.0, 1.0, ramp)
    envelope[end - ramp : end] *= np.linspace(1.0, 0.0, ramp)
    return envelope


def _lowpass_random(
    rng: np.random.Generator,
    length: int,
    sample_rate: int,
    cutoff_hz: float,
) -> np.ndarray:
    values = rng.normal(size=length)
    spectrum = np.fft.rfft(values)
    frequencies = np.fft.rfftfreq(length, d=1.0 / sample_rate)
    gain = 1.0 / (1.0 + (frequencies / max(cutoff_hz, 1.0)) ** 2)
    smoothed = np.fft.irfft(spectrum * gain, n=length)
    return smoothed / max(float(np.max(np.abs(smoothed))), 1e-12)


def _aerator_noise(
    length: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    time = np.arange(length, dtype=np.float64) / sample_rate
    signal = np.zeros(length, dtype=np.float64)
    harmonic_amplitudes = [1.0, 0.52, 0.31, 0.18, 0.11, 0.07]
    for harmonic, amplitude in enumerate(harmonic_amplitudes, start=1):
        frequency = 92.0 * harmonic + (harmonic % 2) * 0.8
        modulation = 1.0 + 0.08 * np.sin(2.0 * np.pi * (0.37 + harmonic * 0.03) * time)
        signal += amplitude * modulation * np.sin(
            2.0 * np.pi * frequency * time + harmonic * 0.41
        )
    rotor = _spectral_noise(rng, length, sample_rate, 60.0, 900.0)
    rotor *= 0.18 * (1.0 + 0.22 * np.sin(2.0 * np.pi * 3.1 * time))
    return 0.035 * signal + 0.018 * rotor


def _feeder_noise(
    length: int,
    sample_rate: int,
    rng: np.random.Generator,
    active_intervals: list[tuple[float, float]],
) -> np.ndarray:
    time = np.arange(length, dtype=np.float64) / sample_rate
    active = np.zeros(length, dtype=np.float64)
    for start_s, end_s in active_intervals:
        active += _smooth_envelope(length, sample_rate, start_s, end_s, ramp_s=0.12)
    active = np.clip(active, 0.0, 1.0)
    motor = np.sin(2.0 * np.pi * 517.0 * time)
    motor += 0.52 * np.sin(2.0 * np.pi * 1034.0 * time + 0.3)
    motor += 0.26 * np.sin(2.0 * np.pi * 1551.0 * time + 1.1)
    auger = _spectral_noise(rng, length, sample_rate, 160.0, 3900.0)
    auger *= 0.7 + 0.3 * np.sin(2.0 * np.pi * 7.4 * time) ** 2
    granule = _spectral_noise(rng, length, sample_rate, 700.0, 6200.0)
    granule *= (rng.random(length) > 0.978).astype(np.float64)
    return active * (0.046 * motor + 0.031 * auger + 0.012 * granule)


def _feeding_activity(
    length: int,
    sample_rate: int,
    rng: np.random.Generator,
    events: list[SyntheticEvent],
) -> tuple[np.ndarray, np.ndarray]:
    feeding = np.zeros(length, dtype=np.float64)
    envelope_total = np.zeros(length, dtype=np.float64)
    for event in events:
        if event.kind != "feeding":
            continue
        start = max(0, int(round(event.start_s * sample_rate)))
        end = min(length, int(round(event.end_s * sample_rate)))
        count = end - start
        if count <= 0:
            continue
        local_rng = np.random.default_rng(
            5000 + int(round(event.start_s * 1000)) + int(event.amplitude * 100)
        )
        time = np.arange(count, dtype=np.float64) / sample_rate
        envelope = _smooth_envelope(
            count, sample_rate, 0.0, count / sample_rate, ramp_s=0.035
        )
        click_times = np.arange(0.045, count / sample_rate - 0.02, 0.118)
        click_times += local_rng.normal(0.0, 0.009, size=click_times.size)
        click_times = np.sort(np.clip(click_times, 0.0, count / sample_rate - 0.01))
        train = np.zeros(count, dtype=np.float64)
        for click_time in click_times:
            train[int(round(click_time * sample_rate))] = local_rng.uniform(0.6, 1.0)
        kernel_count = max(8, int(0.016 * sample_rate))
        kernel_time = np.arange(kernel_count, dtype=np.float64) / sample_rate
        kernel_noise = local_rng.normal(size=kernel_count)
        kernel = (
            kernel_noise * np.exp(-kernel_time / 0.0032)
            + 0.55 * np.sin(2.0 * np.pi * 470.0 * kernel_time)
            * np.exp(-kernel_time / 0.0045)
        )
        clicks = np.convolve(train, kernel, mode="same")
        clicks /= max(float(np.sqrt(np.mean(clicks * clicks))), 1e-12)
        chewing = _spectral_noise(local_rng, count, sample_rate, 240.0, 4200.0)
        chewing = 0.48 * clicks + 0.34 * chewing
        water = _spectral_noise(local_rng, count, sample_rate, 90.0, 6800.0)
        water *= 0.55 + 0.45 * np.abs(
            _lowpass_random(local_rng, count, sample_rate, cutoff_hz=1.8)
        )
        surface = _spectral_noise(local_rng, count, sample_rate, 180.0, 5600.0)
        surface *= 0.25 + 0.75 * np.clip(
            _lowpass_random(local_rng, count, sample_rate, cutoff_hz=0.7), 0.0, 1.0
        )
        local = event.amplitude * envelope * (0.060 * chewing + 0.026 * water + 0.014 * surface)
        feeding[start:end] += local
        envelope_total[start:end] += envelope
        del time
    return feeding, np.clip(envelope_total, 0.0, 1.0)


def _ambient_noise(
    length: int,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    broadband = _spectral_noise(rng, length, sample_rate, 50.0, 7400.0)
    colored = _spectral_noise(rng, length, sample_rate, 60.0, 600.0)
    return 0.0055 * broadband + 0.0035 * colored


def _shift(signal: np.ndarray, samples: int) -> np.ndarray:
    if samples == 0:
        return signal
    result = np.zeros_like(signal)
    if samples > 0:
        result[samples:] = signal[:-samples]
    else:
        result[:samples] = signal[-samples:]
    return result


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def generate_dataset(
    output_dir: str | Path,
    seed: int = 20261201,
    scenario: str = "nominal",
) -> dict[str, Any]:
    """Generate a deterministic multi-channel dataset without network access."""
    if scenario not in {"nominal", "degraded"}:
        raise ValueError("scenario 只能是 nominal 或 degraded")
    output = Path(output_dir).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    recordings_dir = output / "recordings"
    refs_dir = output / "noise_refs"
    truth_dir = output / "ground_truth"
    for directory in (recordings_dir, refs_dir, truth_dir):
        directory.mkdir(parents=True, exist_ok=True)

    sample_rate = 16000
    duration_s = 44.0
    length = int(round(duration_s * sample_rate))
    channel_names = ["ch01", "ch02", "ch03", "ch04"]
    channel_gain = {"ch01": 1.0, "ch02": 0.82, "ch03": 0.66, "ch04": 0.58}
    channel_delay_s = {"ch01": 0.0, "ch02": 0.002, "ch03": 0.004, "ch04": 0.006}
    channel_positions = {
        "ch01": "inlet-east",
        "ch02": "inlet-west",
        "ch03": "center",
        "ch04": "outlet",
    }
    feed_intervals = [
        (6.8, 9.3),
        (17.8, 20.0),
        (30.2, 33.5),
        (40.0, 41.0),
    ]
    feed_rows = [
        {
            "feed_id": "F-001",
            "start_s": 7.0,
            "end_s": 8.2,
            "amount_kg": 1.60,
            "note": "morning",
        },
        {
            "feed_id": "F-002",
            "start_s": 18.0,
            "end_s": 18.8,
            "amount_kg": 0.90,
            "note": "midday",
        },
        {
            "feed_id": "F-003",
            "start_s": 30.5,
            "end_s": 32.0,
            "amount_kg": 1.40,
            "note": "afternoon",
        },
        {
            "feed_id": "F-004",
            "start_s": 40.0,
            "end_s": 41.0,
            "amount_kg": 0.60,
            "note": "control-no-response",
        },
    ]
    all_channels = tuple(channel_names)
    truth_events = [
        SyntheticEvent("GT-01", 8.45, 11.10, 0.95, all_channels),
        SyntheticEvent("GT-02", 19.45, 20.20, 0.52, all_channels),
        SyntheticEvent("GT-03", 32.35, 36.05, 1.35, all_channels),
    ]
    channel_only_events = [
        SyntheticEvent("AUX-01", 24.50, 25.30, 1.30, ("ch02",))
    ]

    feeder_source = _feeder_noise(
        length, sample_rate, np.random.default_rng(seed + 101), feed_intervals
    )
    aerator_source = _aerator_noise(
        length, sample_rate, np.random.default_rng(seed + 202)
    )
    feeding_source, feeding_envelope = _feeding_activity(
        length, sample_rate, np.random.default_rng(seed + 303), truth_events
    )
    aux_source, _ = _feeding_activity(
        length, sample_rate, np.random.default_rng(seed + 404), channel_only_events
    )

    session_channels: list[np.ndarray] = []
    feeding_channels: list[np.ndarray] = []
    interference_channels: list[np.ndarray] = []
    available_channels = channel_names[:3] if scenario == "degraded" else channel_names
    for channel_index, name in enumerate(available_channels):
        gain = channel_gain[name]
        delay = int(round(channel_delay_s[name] * sample_rate))
        ambient = _ambient_noise(
            length, sample_rate, np.random.default_rng(seed + 700 + channel_index)
        )
        feeding_channel = gain * _shift(feeding_source, delay)
        if name == "ch02":
            feeding_channel += gain * 0.85 * _shift(aux_source, delay)
        equipment_channel = gain * (
            _shift(feeder_source, delay) + _shift(aerator_source, delay)
        )
        interference_channel = equipment_channel + ambient
        mix = feeding_channel + interference_channel
        session_channels.append(mix)
        feeding_channels.append(feeding_channel)
        interference_channels.append(interference_channel)

    session = np.column_stack(session_channels)
    feeding_component = np.column_stack(feeding_channels)
    interference_component = np.column_stack(interference_channels)
    peak = max(
        float(np.max(np.abs(session))),
        float(np.max(np.abs(feeding_component))),
        float(np.max(np.abs(interference_component))),
    )
    if peak > 0.94:
        scale = 0.94 / peak
        session *= scale
        feeding_component *= scale
        interference_component *= scale

    write_wav(recordings_dir / "session.wav", session, sample_rate)
    write_wav(truth_dir / "feeding_component.wav", feeding_component, sample_rate)
    write_wav(
        truth_dir / "equipment_component.wav", interference_component, sample_rate
    )

    ref_length = int(round(12.0 * sample_rate))
    reference_specs: dict[str, dict[str, str]] = {}
    for channel_index, name in enumerate(channel_names):
        gain = channel_gain[name]
        delay = int(round(channel_delay_s[name] * sample_rate))
        feeder_only = gain * _shift(
            _feeder_noise(
                ref_length,
                sample_rate,
                np.random.default_rng(seed + 900 + channel_index),
                [(0.0, 12.0)],
            ),
            delay,
        )
        aerator_only = gain * _shift(
            _aerator_noise(
                ref_length, sample_rate, np.random.default_rng(seed + 1000 + channel_index)
            ),
            delay,
        )
        ambient_ref = 0.6 * _ambient_noise(
            ref_length,
            sample_rate,
            np.random.default_rng(seed + 1100 + channel_index),
        )
        feeder_only = feeder_only[:ref_length] + ambient_ref
        aerator_only = aerator_only[:ref_length] + ambient_ref
        missing_feeder = scenario == "degraded" and name == "ch03"
        missing_all = scenario == "degraded" and name == "ch04"
        refs: dict[str, str] = {}
        if not missing_all and not missing_feeder:
            feeder_name = f"{name}_feeder.wav"
            write_wav(refs_dir / feeder_name, feeder_only, sample_rate)
            refs["feeder"] = f"noise_refs/{feeder_name}"
        if not missing_all:
            aerator_name = f"{name}_aerator.wav"
            write_wav(refs_dir / aerator_name, aerator_only, sample_rate)
            refs["aerator"] = f"noise_refs/{aerator_name}"
        reference_specs[name] = refs

    with (output / "feeding_log.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["feed_id", "start_s", "end_s", "amount_kg", "note"]
        )
        writer.writeheader()
        writer.writerows(feed_rows)

    channel_specs = []
    for channel_index, name in enumerate(channel_names):
        channel_specs.append(
            {
                "name": name,
                "index": channel_index,
                "position": channel_positions[name],
                "gain": channel_gain[name],
                "boundary_tolerance_s": round(
                    float(np.clip(0.35 + abs(channel_index - 2) * 0.08, 0.35, 0.6)), 3
                ),
                "noise_references": reference_specs[name],
            }
        )

    manifest: dict[str, Any] = {
        "dataset_id": f"aquaculture-demo-{scenario}",
        "sample_rate": sample_rate,
        "duration_s": duration_s,
        "recording": "recordings/session.wav",
        "feeding_log": "feeding_log.csv",
        "truth": "truth.json",
        "noise_devices": ["feeder", "aerator"],
        "channels": channel_specs,
        "truth_components": {
            "feeding": "ground_truth/feeding_component.wav",
            "equipment": "ground_truth/equipment_component.wav",
        },
        "processing": (
            {"frame_length": 1000, "hop_length": 300}
            if scenario == "degraded"
            else {}
        ),
    }
    _json_dump(output / "manifest.json", manifest)

    truth = {
        "dataset_id": manifest["dataset_id"],
        "duration_s": duration_s,
        "sample_rate": sample_rate,
        "events": [
            {
                "id": event.event_id,
                "start_s": event.start_s,
                "end_s": event.end_s,
                "amplitude": event.amplitude,
                "channels": list(event.channels),
                "kind": event.kind,
            }
            for event in truth_events
        ],
        "single_channel_events": [
            {
                "id": event.event_id,
                "start_s": event.start_s,
                "end_s": event.end_s,
                "amplitude": event.amplitude,
                "channels": list(event.channels),
                "kind": "single_channel_artifact",
            }
            for event in channel_only_events
        ],
        "interference_intervals": [
            {"start_s": start, "end_s": end, "source": "feeder+aerator"}
            for start, end in feed_intervals
        ],
        "separation_eval_intervals": [
            {"event_id": event.event_id, "start_s": event.start_s, "end_s": event.end_s}
            for event in truth_events
        ],
        "feeding_windows": feed_rows,
        "notes": (
            "GT events are present on all non-degraded channels; AUX-01 exists only "
            "on ch02 and must be routed to review instead of the final timeline."
        ),
    }
    _json_dump(output / "truth.json", truth)
    return {
        "output_dir": str(output),
        "manifest": str(output / "manifest.json"),
        "truth": str(output / "truth.json"),
        "scenario": scenario,
        "channels": available_channels,
        "duration_s": duration_s,
        "events": len(truth_events),
        "single_channel_events": len(channel_only_events),
        "seed": seed,
    }


def load_truth(dataset_dir: str | Path, manifest: dict[str, Any]) -> dict[str, Any]:
    base = Path(dataset_dir).expanduser().resolve()
    truth_path = base / manifest.get("truth", "truth.json")
    with truth_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)
