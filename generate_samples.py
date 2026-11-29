#!/usr/bin/env python3
"""Generate deterministic synthetic research batches with numerical ground truth."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import wave
from pathlib import Path
from typing import Any

import numpy as np


INSTRUMENTS: dict[str, dict[str, float]] = {
    "erhu": {
        "f0_hz": 293.6648,
        "attack_tau_s": 0.0055,
        "decay_tau_s": 0.30,
        "body_peak_hz": 587.3295,
        "body_strength": 1.45,
        "body_width_hz": 185.0,
        "bow_noise_level": 0.026,
        "amplitude_tilt": 0.80,
    },
    "pipa": {
        "f0_hz": 261.6256,
        "attack_tau_s": 0.0040,
        "decay_tau_s": 0.235,
        "body_peak_hz": 523.2511,
        "body_strength": 1.30,
        "body_width_hz": 155.0,
        "bow_noise_level": 0.020,
        "amplitude_tilt": 0.76,
    },
    "sheng": {
        "f0_hz": 523.2511,
        "attack_tau_s": 0.0070,
        "decay_tau_s": 0.34,
        "body_peak_hz": 1046.5023,
        "body_strength": 1.15,
        "body_width_hz": 245.0,
        "bow_noise_level": 0.030,
        "amplitude_tilt": 0.84,
    },
}


BODY_BANDS = {
    "erhu": (180.0, 1800.0),
    "pipa": (160.0, 1500.0),
    "sheng": (220.0, 2200.0),
}

BOW_BANDS = {
    "erhu": (3000.0, 10000.0),
    "pipa": (4000.0, 12000.0),
    "sheng": (2500.0, 12000.0),
}

SAMPLE_RATE = 48000


def _band_noise(
    rng: np.random.Generator,
    count: int,
    sample_rate: int,
    low_hz: float,
    high_hz: float,
) -> np.ndarray:
    noise = rng.normal(0.0, 1.0, count)
    spectrum = np.fft.rfft(noise)
    frequencies = np.fft.rfftfreq(count, d=1.0 / sample_rate)
    weight = np.zeros_like(frequencies)
    edge = max(20.0, 0.08 * (high_hz - low_hz))
    rising = (frequencies >= low_hz) & (frequencies <= low_hz + edge)
    flat = (frequencies > low_hz + edge) & (frequencies < high_hz - edge)
    falling = (frequencies >= high_hz - edge) & (frequencies <= high_hz)
    weight[rising] = 0.5 - 0.5 * np.cos(
        np.pi * (frequencies[rising] - low_hz) / edge
    )
    weight[flat] = 1.0
    weight[falling] = 0.5 + 0.5 * np.cos(
        np.pi * (frequencies[falling] - (high_hz - edge)) / edge
    )
    shaped = np.fft.irfft(spectrum * weight, n=count)
    rms = float(np.sqrt(np.mean(shaped**2)))
    return shaped / max(rms, sys_epsilon())


def sys_epsilon() -> float:
    return float(np.finfo(float).eps)


def _body_gain(
    frequencies: np.ndarray,
    peak_hz: float,
    width_hz: float,
    strength: float,
) -> np.ndarray:
    return 1.0 + strength * np.exp(
        -0.5 * ((frequencies - peak_hz) / width_hz) ** 2
    )


def _harmonic_model(
    params: dict[str, float], sample_rate: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    f0 = params["f0_hz"]
    harmonics = np.arange(1, 33, dtype=np.float64)
    frequencies = harmonics * f0
    valid = frequencies < 0.47 * sample_rate
    harmonics = harmonics[valid]
    frequencies = frequencies[valid]
    amplitudes = (harmonics ** (-params["amplitude_tilt"])) * _body_gain(
        frequencies,
        params["body_peak_hz"],
        params["body_width_hz"],
        params["body_strength"],
    )
    return harmonics, frequencies, amplitudes, amplitudes**2


def synthesize_note(
    params: dict[str, float],
    instrument: str,
    seed: int,
    sample_rate: int = SAMPLE_RATE,
    duration_s: float = 1.65,
) -> tuple[np.ndarray, dict[str, Any]]:
    rng = np.random.default_rng(seed)
    count = int(round(duration_s * sample_rate))
    times = np.arange(count, dtype=np.float64) / sample_rate
    onset_s = 0.030
    stable_end_s = 0.96
    local = np.maximum(0.0, times - onset_s)
    active = times >= onset_s
    attack = np.where(active, 1.0 - np.exp(-local / params["attack_tau_s"]), 0.0)
    decay = np.ones_like(times)
    decay_mask = times > stable_end_s
    decay[decay_mask] = np.exp(
        -(times[decay_mask] - stable_end_s) / params["decay_tau_s"]
    )
    envelope = attack * decay

    harmonics, frequencies, amplitudes, energies = _harmonic_model(
        params, sample_rate
    )
    phases = rng.uniform(0.0, 2.0 * np.pi, harmonics.size)
    tonal = np.zeros_like(times)
    for frequency, amplitude, phase in zip(frequencies, amplitudes, phases):
        tonal += amplitude * np.cos(2.0 * np.pi * frequency * times + phase)
    tonal *= envelope

    stable_mask = (times >= onset_s + 0.08) & (times <= stable_end_s - 0.05)
    tonal_rms = float(np.sqrt(np.mean(tonal[stable_mask] ** 2)))
    low, high = BOW_BANDS[instrument]
    excitation = _band_noise(rng, count, sample_rate, low, high)
    excitation *= params["bow_noise_level"] * tonal_rms * envelope

    direct = tonal + excitation
    reflected = direct.copy()
    for delay_s, gain in ((0.012, 0.22), (0.029, 0.10), (0.047, 0.045)):
        delay = int(round(delay_s * sample_rate))
        if delay < count:
            reflected[delay:] += gain * direct[:-delay]
    room = rng.normal(0.0, 0.000004, count)
    signal = reflected + room
    peak = float(np.max(np.abs(signal)))
    signal = 0.62 * signal / max(peak, sys_epsilon())

    body_low, body_high = BODY_BANDS[instrument]
    body_mask = (frequencies >= body_low) & (frequencies <= body_high)
    body_ratio = float(np.sum(energies[body_mask]) / np.sum(energies))
    truth = {
        "f0_hz": float(params["f0_hz"]),
        "harmonic_frequencies_hz": [float(value) for value in frequencies],
        "harmonic_relative_energies": [
            float(value / np.max(energies)) for value in energies
        ],
        "decay_tau_s": float(params["decay_tau_s"]),
        "attack_tau_s": float(params["attack_tau_s"]),
        "body_resonance_peak_hz": float(params["body_peak_hz"]),
        "body_resonance_width_hz": float(params["body_width_hz"]),
        "body_resonance_strength": float(params["body_strength"]),
        "body_resonance_energy_ratio_db": float(
            10.0 * math.log10(max(body_ratio, sys_epsilon()))
        ),
        "bow_noise_level_relative_to_tonal_rms": float(
            params["bow_noise_level"]
        ),
        "early_reflection_taps": [
            {"delay_ms": 12.0, "gain": 0.22},
            {"delay_ms": 29.0, "gain": 0.10},
            {"delay_ms": 47.0, "gain": 0.045},
        ],
        "onset_s": onset_s,
        "stable_end_s": stable_end_s,
        "duration_s": duration_s,
    }
    return signal, truth


def write_pcm16(
    path: Path,
    signal: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    channels: int = 1,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(signal, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    if channels == 2:
        pcm = np.column_stack((pcm, pcm)).reshape(-1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def _params_for(
    instrument: str,
    scenario: str,
    performer_index: int,
) -> dict[str, float]:
    params = dict(INSTRUMENTS[instrument])
    if performer_index == 1:
        params["attack_tau_s"] *= 1.08
        params["decay_tau_s"] *= 0.94
        params["body_width_hz"] *= 1.06
    if scenario in {"bow", "combined"}:
        params["attack_tau_s"] *= 3.2
        params["bow_noise_level"] *= 4.2
    if scenario in {"body", "combined"}:
        params["body_peak_hz"] += params["f0_hz"]
        params["body_strength"] *= 1.65
        params["body_width_hz"] *= 1.30
    return params


def generate_demo_batch(root: Path, seed: int = 20261130) -> dict[str, Any]:
    batch_dir = root / "demo_batch"
    if batch_dir.exists():
        shutil.rmtree(batch_dir)
    audio_dir = batch_dir / "audio"
    audio_dir.mkdir(parents=True)
    notes: list[dict[str, Any]] = []
    pairs: list[dict[str, Any]] = []
    truth_notes: dict[str, Any] = {}
    pair_truth: dict[str, Any] = {}

    scenarios = ("control", "bow", "body")
    performers = ("P1", "P2")
    pair_counter = 0
    for instrument in INSTRUMENTS:
        for performer_index, performer in enumerate(performers):
            performer_scenarios = list(scenarios)
            if performer_index == 0:
                performer_scenarios.append("combined")
            for scenario in performer_scenarios:
                pair_counter += 1
                pair_id = f"pair_{pair_counter:03d}"
                base_seed = seed + pair_counter * 1000 + performer_index * 37
                before_params = _params_for(instrument, "control", performer_index)
                after_params = _params_for(instrument, scenario, performer_index)
                before_signal, before_truth = synthesize_note(
                    before_params, instrument, base_seed
                )
                after_signal, after_truth = synthesize_note(
                    after_params, instrument, base_seed
                )
                before_id = f"{instrument}_{performer}_{scenario}_before"
                after_id = f"{instrument}_{performer}_{scenario}_after"
                before_file = f"{before_id}.wav"
                after_file = f"{after_id}.wav"
                write_pcm16(audio_dir / before_file, before_signal)
                write_pcm16(audio_dir / after_file, after_signal)
                for note_id, variant, audio_file, note_truth, params in (
                    (
                        before_id,
                        "before",
                        before_file,
                        before_truth,
                        before_params,
                    ),
                    (
                        after_id,
                        "after",
                        after_file,
                        after_truth,
                        after_params,
                    ),
                ):
                    notes.append(
                        {
                            "note_id": note_id,
                            "audio_file": f"audio/{audio_file}",
                            "start_sample": 0,
                            "end_sample": int(round(note_truth["duration_s"] * SAMPLE_RATE)),
                            "pitch_hz": round(INSTRUMENTS[instrument]["f0_hz"], 6),
                            "performer": performer,
                            "instrument": instrument,
                            "pair_id": pair_id,
                            "variant": variant,
                        }
                    )
                    truth_notes[note_id] = {
                        **note_truth,
                        "instrument": instrument,
                        "performer": performer,
                        "pair_id": pair_id,
                        "variant": variant,
                        "scenario": scenario,
                        "model_params": params,
                    }
                pairs.append(
                    {
                        "pair_id": pair_id,
                        "before_note_id": before_id,
                        "after_note_id": after_id,
                    }
                )
                pair_truth[pair_id] = {
                    "instrument": instrument,
                    "performer": performer,
                    "scenario": scenario,
                    "expected_attribution": (
                        "none"
                        if scenario == "control"
                        else "bow"
                        if scenario == "bow"
                        else "body"
                        if scenario == "body"
                        else "bow+body"
                    ),
                }

    manifest = {
        "batch_id": "demo_batch",
        "expected_sample_rate": SAMPLE_RATE,
        "expected_channels": 1,
        "audio_dir": "audio",
        "notes_file": "notes.json",
        "pairs_file": "pairs.json",
        "description": "固定种子合成的二胡、琵琶、笙改良前后配对样本",
    }
    _write_json(batch_dir / "manifest.json", manifest)
    _write_json(batch_dir / "notes.json", {"notes": notes})
    _write_json(batch_dir / "pairs.json", {"pairs": pairs})
    _write_json(
        batch_dir / "truth.json",
        {
            "sample_rate": SAMPLE_RATE,
            "seed": seed,
            "notes": truth_notes,
            "pairs": pair_truth,
        },
    )
    return {
        "batch_dir": str(batch_dir),
        "note_count": len(notes),
        "pair_count": len(pairs),
        "truth_file": str(batch_dir / "truth.json"),
    }


def generate_validation_batch(root: Path, seed: int = 20261131) -> dict[str, Any]:
    batch_dir = root / "validation_batch"
    if batch_dir.exists():
        shutil.rmtree(batch_dir)
    audio_dir = batch_dir / "audio"
    audio_dir.mkdir(parents=True)
    params = _params_for("erhu", "control", 0)
    signal, truth = synthesize_note(params, "erhu", seed)
    write_pcm16(audio_dir / "valid_before.wav", signal)
    write_pcm16(audio_dir / "valid_after.wav", signal)
    write_pcm16(audio_dir / "wrong_rate.wav", signal, sample_rate=44100)
    write_pcm16(audio_dir / "stereo.wav", signal, channels=2)
    write_pcm16(audio_dir / "range.wav", signal)
    write_pcm16(audio_dir / "orphan.wav", signal)
    write_pcm16(audio_dir / "broken_before.wav", signal)
    frame_count = int(signal.size)

    notes = [
        {
            "note_id": "valid_before",
            "audio_file": "audio/valid_before.wav",
            "start_sample": 0,
            "end_sample": frame_count,
            "pitch_hz": params["f0_hz"],
            "performer": "P1",
            "instrument": "erhu",
            "pair_id": "valid_pair",
            "variant": "before",
        },
        {
            "note_id": "valid_after",
            "audio_file": "audio/valid_after.wav",
            "start_sample": 0,
            "end_sample": frame_count,
            "pitch_hz": params["f0_hz"],
            "performer": "P1",
            "instrument": "erhu",
            "pair_id": "valid_pair",
            "variant": "after",
        },
        {
            "note_id": "bad_sample_rate",
            "audio_file": "audio/wrong_rate.wav",
            "start_sample": 0,
            "end_sample": int(0.8 * 48000),
            "pitch_hz": params["f0_hz"],
            "performer": "P2",
            "instrument": "erhu",
            "pair_id": "bad_rate_pair",
            "variant": "before",
        },
        {
            "note_id": "bad_channels",
            "audio_file": "audio/stereo.wav",
            "start_sample": 0,
            "end_sample": int(0.8 * 48000),
            "pitch_hz": params["f0_hz"],
            "performer": "P2",
            "instrument": "erhu",
            "pair_id": "bad_channel_pair",
            "variant": "before",
        },
        {
            "note_id": "bad_range",
            "audio_file": "audio/range.wav",
            "start_sample": 0,
            "end_sample": frame_count + 200,
            "pitch_hz": params["f0_hz"],
            "performer": "P2",
            "instrument": "erhu",
            "pair_id": "bad_range_pair",
            "variant": "before",
        },
        {
            "note_id": "orphan",
            "audio_file": "audio/orphan.wav",
            "start_sample": 0,
            "end_sample": frame_count,
            "pitch_hz": params["f0_hz"],
            "performer": "P2",
            "instrument": "erhu",
            "pair_id": "orphan_pair",
            "variant": "before",
        },
        {
            "note_id": "broken_before",
            "audio_file": "audio/broken_before.wav",
            "start_sample": 0,
            "end_sample": frame_count,
            "pitch_hz": params["f0_hz"],
            "performer": "P2",
            "instrument": "erhu",
            "pair_id": "broken_pair",
            "variant": "before",
        },
    ]
    pairs = [
        {
            "pair_id": "valid_pair",
            "before_note_id": "valid_before",
            "after_note_id": "valid_after",
        },
        {
            "pair_id": "broken_pair",
            "before_note_id": "broken_before",
            "after_note_id": "does_not_exist",
        },
    ]
    manifest = {
        "batch_id": "validation_batch",
        "expected_sample_rate": SAMPLE_RATE,
        "expected_channels": 1,
        "audio_dir": "audio",
        "notes_file": "notes.json",
        "pairs_file": "pairs.json",
        "description": "包含采样率、声道、越界、缺失配对等坏输入的校验批次",
    }
    _write_json(batch_dir / "manifest.json", manifest)
    _write_json(batch_dir / "notes.json", {"notes": notes})
    _write_json(batch_dir / "pairs.json", {"pairs": pairs})
    _write_json(
        batch_dir / "truth.json",
        {"sample_rate": SAMPLE_RATE, "valid_note_truth": {**truth, "instrument": "erhu"}},
    )
    return {
        "batch_dir": str(batch_dir),
        "note_count": len(notes),
        "pair_count": len(pairs),
        "truth_file": str(batch_dir / "truth.json"),
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", default="samples", help="样本根目录")
    parser.add_argument("--seed", type=int, default=20261130, help="固定随机种子")
    parser.add_argument(
        "--skip-validation",
        action="store_true",
        help="只生成正常演示批次",
    )
    args = parser.parse_args()
    root = Path(args.output_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    demo = generate_demo_batch(root, args.seed)
    result: dict[str, Any] = {"demo": demo}
    if not args.skip_validation:
        result["validation"] = generate_validation_batch(root, args.seed + 1)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
