from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np

from .audio import write_pcm_audio
from .reporting import write_json


SYNTH_PROFILE_ORDER = ("long_pause", "fast_speech")

SYNTH_DEFAULTS: dict[str, Any] = {
    "seed": 20261204,
    "sample_rate": 16000,
    "profiles": {
        "long_pause": {
            "speech_durations_seconds": [1.05, 1.20, 0.95, 1.10, 1.25],
            "silence_durations_seconds": [0.85, 1.75, 0.80, 2.10],
            "lead_silence_seconds": 0.40,
            "tail_silence_seconds": 0.55,
            "syllables_per_second": 3.8,
            "f0_hz": 128.0,
            "noise_level_dbfs": -54.0,
            "speech_level_dbfs": -13.0,
        },
        "fast_speech": {
            "speech_durations_seconds": [0.62, 0.70, 0.48, 0.58, 0.76],
            "silence_durations_seconds": [0.36, 0.32, 0.42, 0.34],
            "lead_silence_seconds": 0.30,
            "tail_silence_seconds": 0.42,
            "syllables_per_second": 7.2,
            "f0_hz": 142.0,
            "noise_level_dbfs": -52.0,
            "speech_level_dbfs": -12.0,
        },
    },
}


class SynthConfigError(ValueError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


def load_synth_config(path: str | Path | None) -> dict[str, Any]:
    config = copy.deepcopy(SYNTH_DEFAULTS)
    if path is None:
        return config
    try:
        from .reporting import read_json

        raw = read_json(path)
    except Exception as exc:
        raise SynthConfigError(f"无法读取合成器配置: {exc}", {"path": str(path)}) from exc
    if not isinstance(raw, dict):
        raise SynthConfigError("合成器配置顶层必须为 JSON 对象")
    if "seed" in raw:
        config["seed"] = raw["seed"]
    if "sample_rate" in raw:
        config["sample_rate"] = raw["sample_rate"]
    profiles = raw.get("profiles")
    if isinstance(profiles, dict):
        for name, values in profiles.items():
            if name not in config["profiles"]:
                raise SynthConfigError("未知合成样本档位", {"profile": name})
            if not isinstance(values, dict):
                raise SynthConfigError("合成样本档位配置必须为对象", {"profile": name})
            config["profiles"][name].update(_normalize_profile_values(values))
    for key in config["profiles"]:
        if key in raw and isinstance(raw[key], dict):
            config["profiles"][key].update(_normalize_profile_values(raw[key]))
    return config


def validate_synth_config(
    config: dict[str, Any], profile_names: list[str]
) -> dict[str, Any]:
    try:
        seed = int(config["seed"])
    except (TypeError, ValueError) as exc:
        raise SynthConfigError("seed 必须为整数") from exc
    try:
        sample_rate = int(config["sample_rate"])
    except (TypeError, ValueError) as exc:
        raise SynthConfigError("sample_rate 必须为整数") from exc
    if sample_rate <= 0:
        raise SynthConfigError("sample_rate 必须为正整数")
    config["seed"] = seed
    config["sample_rate"] = sample_rate
    for name in profile_names:
        if name not in config["profiles"]:
            raise SynthConfigError("未知合成样本档位", {"profile": name})
        profile = config["profiles"][name]
        speech = profile["speech_durations_seconds"]
        silences = profile["silence_durations_seconds"]
        if not isinstance(speech, list) or not speech:
            raise SynthConfigError(
                "speech_durations_seconds 必须为非空数组", {"profile": name}
            )
        if not isinstance(silences, list):
            raise SynthConfigError(
                "silence_durations_seconds 必须为数组", {"profile": name}
            )
        if len(silences) != len(speech) - 1:
            raise SynthConfigError(
                "内部静音数量应比语音段数量少一",
                {
                    "profile": name,
                    "speech_count": len(speech),
                    "silence_count": len(silences),
                },
            )
        numeric_fields = (
            "lead_silence_seconds",
            "tail_silence_seconds",
            "syllables_per_second",
            "f0_hz",
            "noise_level_dbfs",
            "speech_level_dbfs",
        )
        for field in numeric_fields:
            try:
                profile[field] = float(profile[field])
            except (TypeError, ValueError) as exc:
                raise SynthConfigError(
                    "合成器配置项必须为数值", {"profile": name, "field": field}
                ) from exc
            if not math.isfinite(profile[field]):
                raise SynthConfigError(
                    "合成器配置项必须为有限数值", {"profile": name, "field": field}
                )
        if profile["syllables_per_second"] <= 0:
            raise SynthConfigError(
                "syllables_per_second 必须为正数", {"profile": name}
            )
        if profile["lead_silence_seconds"] < 0 or profile["tail_silence_seconds"] < 0:
            raise SynthConfigError(
                "首尾静音时长不得为负", {"profile": name}
            )
        if min(speech) < 0 or min(silences) < 0:
            raise SynthConfigError(
                "语音与静音时长不得为负", {"profile": name}
            )
    return config


def synthesize_profile(
    config: dict[str, Any], profile_name: str
) -> tuple[np.ndarray, dict[str, Any]]:
    sample_rate = int(config["sample_rate"])
    base_seed = int(config["seed"])
    profile_index = SYNTH_PROFILE_ORDER.index(profile_name)
    rng = np.random.default_rng(base_seed + profile_index * 104729)
    profile = config["profiles"][profile_name]
    speech_durations = [float(value) for value in profile["speech_durations_seconds"]]
    silence_durations = [float(value) for value in profile["silence_durations_seconds"]]
    lead = float(profile["lead_silence_seconds"])
    tail = float(profile["tail_silence_seconds"])
    speech_segments: list[dict[str, Any]] = []
    silence_segments: list[dict[str, Any]] = []
    cursor = 0

    lead_samples = _seconds_to_samples(lead, sample_rate)
    if lead_samples > 0:
        silence_segments.append(
            _truth_segment("lead", lead_samples, cursor, sample_rate)
        )
        cursor += lead_samples
    for speech_index, duration in enumerate(speech_durations):
        count = max(1, _seconds_to_samples(duration, sample_rate))
        speech_segments.append(
            _truth_segment(str(speech_index), count, cursor, sample_rate)
        )
        cursor += count
        if speech_index < len(silence_durations):
            silence_count = _seconds_to_samples(silence_durations[speech_index], sample_rate)
            if silence_count > 0:
                silence_segments.append(
                    _truth_segment(
                        f"internal_{speech_index}", silence_count, cursor, sample_rate
                    )
                )
                cursor += silence_count
    tail_samples = _seconds_to_samples(tail, sample_rate)
    if tail_samples > 0:
        silence_segments.append(
            _truth_segment("tail", tail_samples, cursor, sample_rate)
        )
        cursor += tail_samples
    total_samples = cursor

    waveform = np.zeros(total_samples, dtype=np.float64)
    noise_rms = 10.0 ** (float(profile["noise_level_dbfs"]) / 20.0)
    noise = rng.normal(0.0, noise_rms, size=total_samples)
    waveform += noise
    speech_target_rms = 10.0 ** (float(profile["speech_level_dbfs"]) / 20.0)
    for index, segment in enumerate(speech_segments):
        start = segment["start_sample"]
        end = segment["end_sample"]
        phrase = _synthesize_phrase(
            end - start,
            sample_rate=sample_rate,
            syllables_per_second=float(profile["syllables_per_second"]),
            f0_hz=float(profile["f0_hz"]) + index * 3.5,
            rng=rng,
            phrase_index=index,
        )
        current_rms = float(np.sqrt(np.mean(np.square(phrase))) + 1e-12)
        phrase *= speech_target_rms / current_rms
        waveform[start:end] += phrase
    waveform = np.clip(waveform, -1.0, 1.0)
    peak = float(np.max(np.abs(waveform)))
    if peak > 0.98:
        waveform *= 0.98 / peak

    boundaries = [
        segment["start_sample"] for segment in speech_segments
    ] + [speech_segments[-1]["end_sample"]]
    internal_silences = [
        segment for segment in silence_segments if segment["label"].startswith("internal")
    ]
    speech_rate = float(profile["syllables_per_second"])
    truth = {
        "profile": profile_name,
        "seed": base_seed + profile_index * 104729,
        "sample_rate": sample_rate,
        "samples": total_samples,
        "duration_seconds": round(total_samples / sample_rate, 9),
        "generator": "deterministic_harmonic_syllabic_speech",
        "speech_rate_features": {
            "syllables_per_second": speech_rate,
            "syllable_interval_ms": round(1000.0 / speech_rate, 9),
            "tempo_ratio_to_4_syllables_per_second": round(speech_rate / 4.0, 9),
            "speech_level_dbfs": profile["speech_level_dbfs"],
            "noise_level_dbfs": profile["noise_level_dbfs"],
        },
        "speech_segments": speech_segments,
        "silence_segments": silence_segments,
        "known_silence_intervals": silence_segments,
        "internal_silence_segments": internal_silences,
        "speech_boundaries_samples": boundaries,
        "lead_silence_samples": lead_samples,
        "tail_silence_samples": tail_samples,
        "profile_config": copy.deepcopy(profile),
    }
    return waveform, {
        "file": f"{profile_name}.wav",
        "truth_file": f"{profile_name}.truth.json",
        "samples": total_samples,
        "duration_seconds": truth["duration_seconds"],
        "speech_rate_features": truth["speech_rate_features"],
        "speech_segment_count": len(speech_segments),
        "silence_segment_count": len(silence_segments),
        "truth": truth,
    }


def generate_samples(
    output_dir: str | Path,
    config: dict[str, Any],
    profile_names: list[str],
) -> dict[str, Any]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    generated: list[dict[str, Any]] = []
    for profile_name in profile_names:
        waveform, truth_entry = synthesize_profile(config, profile_name)
        audio_path = target / truth_entry["file"]
        truth_path = target / truth_entry["truth_file"]
        write_pcm_audio(audio_path, waveform, int(config["sample_rate"]))
        write_json(truth_path, truth_entry["truth"])
        generated.append(truth_entry)
    report = {
        "status": "ok",
        "error_code": 0,
        "error_marker": None,
        "error": None,
        "command": "synth",
        "seed": config["seed"],
        "sample_rate": config["sample_rate"],
        "profiles": profile_names,
        "generated": generated,
        "config": config,
    }
    write_json(target / "synth_report.json", report)
    write_json(target / "synthesis_config.json", config)
    write_json(
        target / "truth.json",
        {
            "seed": config["seed"],
            "sample_rate": config["sample_rate"],
            "profiles": {
                item["truth"]["profile"]: item["truth"] for item in generated
            },
        },
    )
    return report


def _synthesize_phrase(
    count: int,
    sample_rate: int,
    syllables_per_second: float,
    f0_hz: float,
    rng: np.random.Generator,
    phrase_index: int,
) -> np.ndarray:
    time = np.arange(count, dtype=np.float64) / sample_rate
    syllable_phase = time * syllables_per_second + phrase_index * 0.37
    syllable_shape = 0.58 + 0.42 * np.square(np.sin(np.pi * syllable_phase))
    slow_breath = 0.92 + 0.08 * np.sin(
        2.0 * np.pi * 0.47 * time + rng.uniform(0.0, 2.0 * np.pi)
    )
    f0 = f0_hz * (
        1.0
        + 0.045 * np.sin(2.0 * np.pi * 1.15 * time + phrase_index * 0.8)
        + 0.018 * np.sin(2.0 * np.pi * 3.7 * time + 0.5)
    )
    phase = 2.0 * np.pi * np.cumsum(f0) / sample_rate
    harmonics = np.zeros(count, dtype=np.float64)
    for harmonic in range(1, 7):
        weight = (1.0 / harmonic) * (0.92 ** harmonic)
        harmonics += weight * np.sin(
            harmonic * phase + harmonic * phrase_index * 0.13
        )
    formant_color = 0.12 * np.sin(2.0 * np.pi * 2.5 * time)
    signal = harmonics * (1.0 + formant_color)
    signal *= syllable_shape * slow_breath
    fade_samples = min(count, max(1, int(round(0.025 * sample_rate))))
    fade = np.linspace(0.0, 1.0, fade_samples, endpoint=True)
    signal[:fade_samples] *= fade
    signal[-fade_samples:] *= fade[::-1]
    return signal


def _truth_segment(label: str, samples: int, start: int, sample_rate: int) -> dict[str, Any]:
    return {
        "label": label,
        "start_sample": int(start),
        "end_sample": int(start + samples),
        "end_sample_exclusive": int(start + samples),
        "duration_samples": int(samples),
        "duration_ms": round(samples * 1000.0 / sample_rate, 6),
        "duration_seconds": round(samples / sample_rate, 9),
    }


def _seconds_to_samples(seconds: float, sample_rate: int) -> int:
    return max(0, int(math.floor(seconds * sample_rate + 0.5)))


def _normalize_profile_values(values: dict[str, Any]) -> dict[str, Any]:
    aliases = {
        "speech_durations_seconds": (
            "speech_durations_seconds",
            "speech_durations",
            "speech_segment_seconds",
        ),
        "silence_durations_seconds": (
            "silence_durations_seconds",
            "silence_durations",
            "pause_seconds",
        ),
        "lead_silence_seconds": ("lead_silence_seconds", "lead_silence"),
        "tail_silence_seconds": ("tail_silence_seconds", "tail_silence"),
        "syllables_per_second": ("syllables_per_second", "speech_rate", "syllable_rate"),
        "f0_hz": ("f0_hz", "base_frequency_hz"),
    }
    normalized: dict[str, Any] = {}
    for canonical, keys in aliases.items():
        for key in keys:
            if key in values:
                normalized[canonical] = values[key]
                break
    for key in (
        "noise_level_dbfs",
        "speech_level_dbfs",
    ):
        if key in values:
            normalized[key] = values[key]
    return normalized
